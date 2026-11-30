from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException
from pymongo.errors import DuplicateKeyError
from . import config, database as store
from .schemas import (
    MIN_PASSWORD_LENGTH,
    UserCreateInput,
    UserInput,
    DepartmentInput,
    ShiftInput,
    AssignmentInput,
    HolidayInput,
)
from .security import current_user, roles, visible_ids, require_visible, password_hash, audit
from .services import (
    get,
    check_open,
    dates,
    bounds,
    serialized,
    enriched_assignments,
    attendance_entries,
    select_today_attendance,
    default_shift_profiles,
    morning_shift,
)

router = APIRouter(tags=['Nhân sự và lịch làm'])
admin = roles('admin')
hr = roles('admin', 'hr')
management = roles('admin', 'hr', 'manager')


@router.get('/users')
def users(include_attendance: bool = False, user=Depends(current_user)):
    ids = visible_ids(user)
    query = {'deleted_at': None}
    if ids is not None:
        query['_id'] = {'$in': ids}
    people = [
        store.public(x) for x in store.db.users.find(query, {'password_hash': 0}).sort('code', 1)
    ]
    if include_attendance and people:
        statuses = employee_attendance_today([person['id'] for person in people])
        for person in people:
            person['attendance_today'] = statuses.get(person['id'], 'not_scheduled')
    return people


def employee_attendance_today(user_ids):
    current = store.now()
    today = current.astimezone(config.TZ).date()
    day = today.isoformat()
    previous_day = (today - timedelta(days=1)).isoformat()
    scope = {'user_id': {'$in': user_ids}}
    leaves = list(
        store.db.requests.find(
            {
                **scope,
                'type': 'leave',
                'status': 'approved',
                'start_date': {'$lte': day},
                'end_date': {'$gte': previous_day},
            }
        )
    )
    profiles = default_shift_profiles(
        store.db.users.find(
            {'_id': {'$in': user_ids}},
            {
                'active': 1,
                'default_shift_id': 1,
                'default_shift_from': 1,
                'joined_date': 1,
            },
        )
    )
    entries = attendance_entries(
        {**scope, 'date': {'$gte': previous_day, '$lte': day}}, leaves, profiles
    )
    summaries = select_today_attendance(entries, leaves, current)
    return {
        **dict.fromkeys(profiles, 'not_scheduled'),
        **{user_id: summary['status'] for user_id, summary in summaries.items()},
    }


def validate_user(data, actor, existing=None):
    if actor['role'] != 'admin' and (
        data.role in ['admin', 'hr'] or (existing and existing['role'] in ['admin', 'hr'])
    ):
        raise HTTPException(403, 'Chỉ Admin quản lý tài khoản Admin/HR')
    if (
        existing
        and existing['_id'] == actor['_id']
        and (not data.active or data.role != actor['role'])
    ):
        raise HTTPException(409, 'Không thể tự khóa hoặc tự đổi quyền tài khoản đang sử dụng')
    if existing and existing['role'] == 'manager' and (data.role != 'manager' or not data.active):
        if store.db.departments.count_documents({'manager_id': existing['_id']}):
            raise HTTPException(409, 'Hãy thay quản lý phòng ban trước khi khóa hoặc đổi quyền')
    if data.department_id:
        get('departments', data.department_id)
    values = data.model_dump(mode='json', exclude={'password'})
    if existing is None or 'default_shift_id' in data.model_fields_set:
        selected = data.default_shift_id
        if not selected:
            morning = morning_shift(store.db.shifts.find({'active': True}))
            selected = morning['_id'] if morning else None
        values['default_shift_id'] = selected
        if selected != (existing or {}).get('default_shift_id'):
            if selected and not store.db.shifts.find_one(
                {'_id': selected, 'active': True}, {'_id': 1}
            ):
                raise HTTPException(422, 'Vui lòng chọn ca làm đang sử dụng')
            values['default_shift_from'] = (
                store.now().astimezone(config.TZ).date().isoformat() if selected else None
            )
    else:
        values.pop('default_shift_id', None)
    values['username'] = data.username.lower()
    if data.password:
        values['password_hash'] = password_hash(data.password)
    return values


def next_employee_code():
    codes = store.db.users.find(
        {'code': {'$regex': '^NV[0-9]+$', '$options': 'i'}}, {'code': 1, '_id': 0}
    )
    highest = max((int(user['code'][2:]) for user in codes), default=0)
    return f'NV{highest + 1:03d}'


@router.post('/users', status_code=201)
@serialized
def create_user(data: UserCreateInput, user=Depends(hr)):
    if not data.password:
        raise HTTPException(422, f'Tài khoản mới cần mật khẩu ít nhất {MIN_PASSWORD_LENGTH} ký tự')
    values = validate_user(data, user)
    doc = {'_id': store.uid(), **values, 'created_at': store.now()}
    for _ in range(3):
        doc['code'] = next_employee_code()
        try:
            store.db.users.insert_one(doc)
            break
        except DuplicateKeyError:
            if store.db.users.find_one({'username': doc['username']}, {'_id': 1}):
                raise HTTPException(409, 'Tên đăng nhập này đã được sử dụng.')
            if not store.db.users.find_one({'code': doc['code']}, {'_id': 1}):
                raise
    else:
        raise HTTPException(409, 'Có thao tác tạo nhân viên đồng thời. Vui lòng lưu lại.')
    audit(user, 'user.create', doc['_id'], after=store.public(doc))
    return store.public(doc)


@router.put('/users/{id}')
@serialized
def update_user(id: str, data: UserInput, user=Depends(hr)):
    old = get('users', id)
    if old.get('deleted_at'):
        raise HTTPException(404, 'Nhân viên đã được xóa khỏi danh sách')
    values = validate_user(data, user, old)
    store.db.users.update_one({'_id': id}, {'$set': values})
    if data.password or not data.active or old['role'] != data.role:
        store.db.sessions.delete_many({'user_id': id})
    after = store.public(get('users', id))
    audit_after = {**after, 'password_changed': True} if data.password else after
    audit(user, 'user.update', id, store.public(old), audit_after)
    return after


@router.delete('/users/{id}')
@serialized
def delete_user(id: str, user=Depends(admin)):
    if id == user['_id']:
        raise HTTPException(409, 'Không thể xóa tài khoản đang đăng nhập')
    target = get('users', id)
    if target.get('deleted_at'):
        return {'message': 'Đã xóa nhân viên khỏi danh sách'}
    if store.db.departments.find_one({'manager_id': id}, {'_id': 1}):
        raise HTTPException(409, 'Hãy thay quản lý phòng ban trước khi xóa nhân viên này')

    changes = {'active': False, 'deleted_at': store.now()}
    store.db.users.update_one({'_id': id}, {'$set': changes})
    store.db.sessions.delete_many({'user_id': id})
    audit(user, 'user.delete', id, before=store.public(target), after=changes)
    return {'message': 'Đã xóa nhân viên khỏi danh sách'}


@router.get('/departments')
def departments(user=Depends(hr)):
    return [store.public(x) for x in store.db.departments.find().sort('name', 1)]


@router.get('/departments/labels')
def department_labels(user=Depends(current_user)):
    ids = visible_ids(user)
    if ids is None:
        query = {}
    else:
        department_ids = store.db.users.distinct('department_id', {'_id': {'$in': ids}})
        query = {'_id': {'$in': department_ids}}
    return [
        store.public(department)
        for department in store.db.departments.find(query, {'name': 1}).sort('name', 1)
    ]


def department_values(data):
    if data.manager_id:
        manager = get('users', data.manager_id)
        if manager['role'] != 'manager' or not manager['active']:
            raise HTTPException(422, 'Trưởng phòng phải là tài khoản Quản lý đang hoạt động')
    return data.model_dump()


@router.post('/departments', status_code=201)
@serialized
def create_department(data: DepartmentInput, user=Depends(hr)):
    doc = {'_id': store.uid(), **department_values(data)}
    store.db.departments.insert_one(doc)
    audit(user, 'department.create', doc['_id'], after=store.public(doc))
    return store.public(doc)


@router.put('/departments/{id}')
@serialized
def update_department(id: str, data: DepartmentInput, user=Depends(hr)):
    old = get('departments', id)
    store.db.departments.update_one({'_id': id}, {'$set': department_values(data)})
    audit(user, 'department.update', id, store.public(old), data.model_dump())
    return store.public(get('departments', id))


@router.delete('/departments/{id}')
@serialized
def delete_department(id: str, user=Depends(hr)):
    old = get('departments', id)
    if store.db.users.count_documents({'department_id': id, 'deleted_at': None}):
        raise HTTPException(409, 'Phòng ban còn nhân viên, hãy chuyển họ sang phòng khác trước')
    store.db.departments.delete_one({'_id': id})
    audit(user, 'department.delete', id, before=store.public(old))
    return {'message': 'Đã xóa phòng ban'}


@router.get('/shifts')
def shifts(user=Depends(current_user)):
    if user['role'] in ('manager', 'employee'):
        profile = default_shift_profiles([user]).get(user['_id'])
        return [profile[1]] if profile else []

    rows = list(store.db.shifts.find().sort('name', 1))
    morning = morning_shift(rows)
    return [
        {**store.public(shift), 'is_default': bool(morning and shift['_id'] == morning['_id'])}
        for shift in rows
    ]


@router.post('/shifts', status_code=201)
@serialized
def create_shift(data: ShiftInput, user=Depends(hr)):
    doc = {'_id': store.uid(), **data.model_dump(mode='json')}
    store.db.shifts.insert_one(doc)
    audit(user, 'shift.create', doc['_id'], after=store.public(doc))
    return store.public(doc)


@router.put('/shifts/{id}')
@serialized
def update_shift(id: str, data: ShiftInput, user=Depends(hr)):
    old = get('shifts', id)
    store.db.shifts.update_one({'_id': id}, {'$set': data.model_dump(mode='json')})
    audit(user, 'shift.update', id, store.public(old), data.model_dump(mode='json'))
    return store.public(get('shifts', id))


@router.delete('/shifts/{id}')
@serialized
def delete_shift(id: str, user=Depends(hr)):
    old = get('shifts', id)
    # Assignments retain their own copy of the shift for attendance and history.
    store.db.shifts.delete_one({'_id': id})
    audit(user, 'shift.delete', id, before=store.public(old))
    return {'message': 'Đã xóa ca làm khỏi danh mục'}


@router.get('/assignments')
def assignments(month: str, user=Depends(current_user)):
    return enriched_assignments(user, month)


@router.post('/assignments', status_code=201)
@serialized
def assign(data: AssignmentInput, user=Depends(management)):
    shift = get('shifts', data.shift_id)
    if not shift['active']:
        raise HTTPException(409, 'Ca làm đã ngưng sử dụng')
    allowed_days = set(shift.get('weekdays', range(7))).intersection(data.weekdays)
    days = [d for d in dates(data.start_date, data.end_date) if d.weekday() in allowed_days]
    if not days:
        raise HTTPException(422, 'Không có ngày nào khớp thứ đã chọn')
    planned = []
    for employee in set(data.user_ids):
        require_visible(user, employee)
        target = get('users', employee)
        if not target['active']:
            raise HTTPException(409, 'Không thể phân ca cho nhân viên đã nghỉ')
        for day in days:
            check_open(day)
            if day.isoformat() < target['joined_date']:
                raise HTTPException(409, 'Không thể phân ca trước ngày vào làm')
            if store.db.assignments.find_one({'user_id': employee, 'date': day.isoformat()}):
                raise HTTPException(
                    409, f'{target["name"]} đã có ca ngày {day}. Hủy ca cũ trước khi đổi'
                )
            start, end, _ = bounds(day, shift)
            neighbors = store.db.assignments.find(
                {
                    'user_id': employee,
                    'date': {
                        '$gte': (day - timedelta(days=1)).isoformat(),
                        '$lte': (day + timedelta(days=1)).isoformat(),
                    },
                }
            )
            for other in neighbors:
                os, oe, _ = bounds(other['date'], other['shift'])
                if start < oe and end > os:
                    raise HTTPException(409, 'Ca làm bị trùng giờ với ca ngày liền kề')
            holiday = store.db.holidays.find_one({'_id': day.isoformat()})
            planned.append(
                {
                    '_id': store.uid(),
                    'user_id': employee,
                    'date': day.isoformat(),
                    'shift_id': shift['_id'],
                    'shift': store.public(shift),
                    'holiday': (holiday or {}).get('name', ''),
                }
            )
    store.db.assignments.insert_many(planned)
    audit(
        user,
        'assignment.create',
        'batch',
        after={
            'count': len(planned),
            'user_ids': data.user_ids,
            'start_date': str(data.start_date),
            'end_date': str(data.end_date),
            'shift_name': shift['name'],
            'weekdays': sorted(allowed_days),
        },
    )
    return {'message': f'Đã phân {len(planned)} ca', 'count': len(planned)}


@router.delete('/assignments/{id}')
@serialized
def delete_assignment(id: str, user=Depends(management)):
    doc = get('assignments', id)
    require_visible(user, doc['user_id'])
    check_open(doc['date'])
    if store.db.attendance.count_documents({'assignment_id': id}):
        raise HTTPException(409, 'Ca đã có chấm công. Hãy dùng đơn bổ sung để điều chỉnh')
    if store.db.requests.count_documents(
        {
            'user_id': doc['user_id'],
            'start_date': {'$lte': doc['date']},
            'end_date': {'$gte': doc['date']},
            'status': {'$in': ['pending', 'approved']},
        }
    ):
        raise HTTPException(409, 'Ca đang có đơn liên quan. Hủy/xử lý đơn trước khi đổi ca')
    store.db.assignments.delete_one({'_id': id})
    audit(user, 'assignment.delete', id, before=store.public(doc))
    return {'message': 'Đã hủy ca'}


@router.get('/holidays')
def holidays(user=Depends(current_user)):
    return [store.public(x) for x in store.db.holidays.find().sort('_id', 1)]


@router.post('/holidays')
@serialized
def set_holiday(data: HolidayInput, user=Depends(hr)):
    day = data.date.isoformat()
    check_open(day)
    old = store.db.holidays.find_one({'_id': day})
    store.db.holidays.update_one({'_id': day}, {'$set': {'name': data.name}}, upsert=True)
    updated = store.db.assignments.update_many({'date': day}, {'$set': {'holiday': data.name}})
    before = {'date': day, 'name': old['name']} if old else None
    audit(
        user,
        'holiday.set',
        day,
        before,
        {**data.model_dump(mode='json'), 'assignments_updated': updated.modified_count},
    )
    return {'message': 'Đã lưu ngày nghỉ lễ'}


@router.delete('/holidays/{day}')
@serialized
def delete_holiday(day: str, user=Depends(hr)):
    check_open(day)
    old = get('holidays', day)
    store.db.holidays.delete_one({'_id': day})
    store.db.assignments.update_many({'date': day}, {'$set': {'holiday': ''}})
    audit(user, 'holiday.delete', day, before=store.public(old))
    return {'message': 'Đã xóa ngày lễ'}
