import calendar
from collections import defaultdict
from datetime import date, timedelta
from functools import wraps
from threading import RLock
from fastapi import HTTPException
from . import database as store, config
from .calculations import CHECKOUT_WINDOW, bounds, calculate, parse_dt
from .security import visible_ids, require_visible, audit

# Single-process deployment: serializes compound business operations and month closing.
# Run ONE Uvicorn worker; use MongoDB transactions before scaling to multiple API processes.
MUTATION_LOCK = RLock()


def serialized(fn):
    @wraps(fn)
    def inner(*args, **kwargs):
        with MUTATION_LOCK:
            return fn(*args, **kwargs)

    return inner


def get(collection, id):
    doc = store.db[collection].find_one({'_id': id})
    if not doc:
        raise HTTPException(404, 'Không tìm thấy dữ liệu')
    return doc


def check_open(day):
    if store.db.months.find_one({'_id': str(day)[:7], 'locked': True}):
        raise HTTPException(409, 'Tháng này đã chốt công. HR phải mở lại trước khi thay đổi')


def month_range(month):
    try:
        first = date.fromisoformat(month + '-01')
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        if len(month) != 7:
            raise ValueError()
        return first.isoformat(), last.isoformat()
    except ValueError:
        raise HTTPException(422, 'Tháng phải có dạng YYYY-MM')


def dates(start, end):
    day = date.fromisoformat(str(start))
    final = date.fromisoformat(str(end))
    while day <= final:
        yield day
        day += timedelta(days=1)


def scoped_query(user, field='user_id'):
    ids = visible_ids(user)
    return {} if ids is None else {field: {'$in': ids}}


def enriched_assignments(user, month):
    start, end = month_range(month)
    query = {**scoped_query(user), 'date': {'$gte': start, '$lte': end}}
    users = {x['_id']: x for x in store.db.users.find({}, {'password_hash': 0})}
    return [
        {
            **store.public(a),
            'employee_name': users.get(a['user_id'], {}).get('name', 'Đã nghỉ việc'),
            'employee_code': users.get(a['user_id'], {}).get('code', ''),
        }
        for a in store.db.assignments.find(query).sort([('date', 1), ('user_id', 1)])
    ]


def morning_shift(shifts):
    candidates = (
        shift
        for shift in shifts
        if shift['active'] and shift['start'] < '12:00' and shift['start'] < shift['end']
    )
    return min(
        candidates,
        key=lambda shift: (shift['_id'] != 'shift-office', shift['start'], shift['_id']),
        default=None,
    )


def default_shift_profiles(people):
    active_people = [person for person in people if person.get('active', True)]
    if not active_people:
        return {}
    active_shifts = list(store.db.shifts.find({'active': True}))
    morning = morning_shift(active_shifts)
    fallback = store.public(morning) if morning else None
    shifts = {shift['_id']: store.public(shift) for shift in active_shifts}
    profiles = {}
    for person in active_people:
        shift = shifts.get(person.get('default_shift_id'), fallback)
        if shift:
            profiles[person['_id']] = (person, shift)
    return profiles


def default_shift_start(person):
    return max(person.get('joined_date') or '', person.get('default_shift_from') or '')


def kiosk_slot(current, person=None):
    local_day = current.astimezone(config.TZ).date()
    days = [local_day + timedelta(days=offset) for offset in (-1, 0, 1)]
    profile = default_shift_profiles([person]).get(person['_id']) if person else None
    shared = []
    scheduled = {}
    if person:
        scheduled = {
            row['date']: row
            for row in store.db.assignments.find(
                {
                    'user_id': person['_id'],
                    'date': {'$in': [day.isoformat() for day in days]},
                }
            )
        }
    else:
        shared = [store.public(shift) for shift in store.db.shifts.find({'active': True})]

    choices = []
    for day in days:
        eligible = profile and day.isoformat() >= default_shift_start(person)
        assignment = scheduled.get(day.isoformat())
        if assignment:
            shifts = [{**assignment['shift'], 'id': assignment['shift_id']}]
        else:
            shifts = [profile[1]] if eligible else shared
        for shift in shifts:
            if not assignment and day.weekday() not in shift.get('weekdays', range(7)):
                continue
            start, end, _ = bounds(day, shift)
            if start - timedelta(minutes=30) <= current <= end:
                choices.append(
                    (assignment is None, abs(current - start), start, shift['id'], day, shift)
                )
    if not choices:
        return local_day.isoformat(), None, 'outside_shift'
    _, _, start, _, day, shift = min(choices)
    status = 'on_time' if current <= start + timedelta(minutes=10) else 'late'
    return day.isoformat(), shift, status


def default_shift_entries(entries, profiles, date_range):
    covered = {(row['user_id'], row['date']) for row, _ in entries if row['shift_id']}
    for user_id, (person, shift) in profiles.items():
        for day in dates(max(date_range['$gte'], default_shift_start(person)), date_range['$lte']):
            day_string = day.isoformat()
            if (user_id, day_string) in covered or day.weekday() not in shift.get(
                'weekdays', range(7)
            ):
                continue
            yield (
                {
                    'id': f"kiosk:{user_id}:{day_string}:{shift['id']}",
                    'user_id': user_id,
                    'date': day_string,
                    'shift_id': shift['id'],
                    'shift': shift,
                },
                None,
            )


def shared_leave_entries(entries, approved, date_range):
    covered = {
        (assignment['user_id'], assignment['date'])
        for assignment, _ in entries
        if assignment['shift_id']
    }
    leave_days = set()
    for request in approved:
        if request['type'] == 'leave':
            start = max(request['start_date'], date_range['$gte'])
            end = min(request['end_date'], date_range['$lte'])
            leave_days.update((request['user_id'], day.isoformat()) for day in dates(start, end))
    uncovered = leave_days - covered
    if not uncovered:
        return []

    # Without a personal assignment, use the earliest active shared shift for that weekday.
    shared_shifts = {}
    for shift in store.db.shifts.find({'active': True}).sort([('start', 1), ('_id', 1)]):
        for weekday in shift.get('weekdays', range(7)):
            shared_shifts.setdefault(weekday, shift)
    uncovered_dates = list({day for _, day in uncovered})
    holidays = {
        h['_id']: h['name'] for h in store.db.holidays.find({'_id': {'$in': uncovered_dates}})
    }
    leave_entries = []
    for user_id, day in uncovered:
        shift = shared_shifts.get(date.fromisoformat(day).weekday())
        if shift:
            leave_entries.append(
                (
                    {
                        'id': f'leave:{user_id}:{day}',
                        'user_id': user_id,
                        'date': day,
                        'shift_id': shift['_id'],
                        'shift': store.public(shift),
                        'holiday': holidays.get(day, ''),
                    },
                    None,
                )
            )
    return leave_entries


def attendance_entries(query, approved=(), defaults=None, default_dates=None):
    # Personal schedules are optional. A shared punch carries its historical shift snapshot.
    schedules = list(store.db.assignments.find(query))
    punches = list(
        store.db.attendance.find(
            {
                '$or': [
                    {'assignment_id': {'$in': [a['_id'] for a in schedules]}},
                    {**query, 'kiosk_status': {'$exists': True}},
                ]
            }
        )
    )
    by_id = {p['assignment_id']: p for p in punches}
    by_slot = {(p['user_id'], p['date'], p['shift_id']): p for p in punches if 'kiosk_status' in p}
    used = set()
    entries = []
    for a in schedules:
        shared = by_slot.get((a['user_id'], a['date'], a['shift_id']))
        if shared:
            used.add(shared['_id'])
        punch = by_id.get(a['_id']) or shared
        if punch:
            used.add(punch['_id'])
        entries.append((store.public(a), punch))
    for p in punches:
        if 'kiosk_status' in p and p['_id'] not in used:
            entries.append(
                (
                    {
                        'id': p['assignment_id'],
                        'user_id': p['user_id'],
                        'date': p['date'],
                        'shift_id': p['shift_id'],
                        'holiday': p.get('holiday', ''),
                    },
                    p,
                )
            )
    for a, p in entries:
        if p and 'kiosk_status' in p:
            a['shift'] = p['shift']
    if defaults:
        entries.extend(default_shift_entries(entries, defaults, default_dates or query['date']))
    if approved:
        entries.extend(shared_leave_entries(entries, approved, query['date']))
    return sorted(
        entries,
        key=lambda entry: (entry[0]['date'], entry[0]['user_id'], entry[0]['shift']['start']),
    )


def select_today_attendance(entries, leaves, current):
    today = current.astimezone(config.TZ).date()
    day = today.isoformat()
    previous_day = (today - timedelta(days=1)).isoformat()
    approved_leaves = {}
    for request in leaves:
        approved_leaves.setdefault(request['user_id'], []).append(request)

    selected = {}
    for assignment, punch in entries:
        user_id, shift_day = assignment['user_id'], assignment['date']
        if shift_day not in (previous_day, day):
            continue
        punch = punch or {}
        check_in = parse_dt(punch.get('check_in'))
        if check_in and check_in > current:
            check_in = None
        check_out = parse_dt(punch.get('check_out')) if check_in else None
        if check_out and check_out > current:
            check_out = None
        event_time = check_in
        if check_out:
            if shift_day != day and check_out.astimezone(config.TZ).date() != today:
                continue
            status = 'checked_out'
        elif assignment['shift_id']:
            start, end, _ = bounds(shift_day, assignment['shift'])
            relevant_until = end + CHECKOUT_WINDOW if check_in else end
            if shift_day != day and relevant_until.date() < today:
                continue
            shift_leaves = [
                r
                for r in approved_leaves.get(user_id, [])
                if r['start_date'] <= shift_day <= r['end_date']
            ]
            open_punch = {**punch, 'check_out': None} if check_in else None
            status = calculate(assignment, open_punch, shift_leaves, current)['status']
            event_time = check_in or start
        elif check_in and shift_day == day:
            status = 'outside_shift'
        else:
            continue

        priority = (
            status in {'working', 'pending_checkout', 'not_checked_in'},
            status != 'scheduled',
            event_time,
        )
        if user_id not in selected or priority > selected[user_id][0]:
            selected[user_id] = (
                priority,
                {
                    'status': status,
                    'shift_name': assignment['shift']['name'],
                    'check_in': check_in,
                    'check_out': check_out,
                },
            )
    return {user_id: summary for user_id, (_, summary) in selected.items()}


def personal_attendance(user, current):
    user_id = user['_id']
    today = current.astimezone(config.TZ).date()
    first_day = today - timedelta(days=6)
    previous_day = today - timedelta(days=1)
    scope = {'user_id': user_id}
    leaves = list(
        store.db.requests.find(
            {
                **scope,
                'type': 'leave',
                'status': 'approved',
                'start_date': {'$lte': today.isoformat()},
                'end_date': {'$gte': previous_day.isoformat()},
            }
        )
    )
    # A checkout on the first chart date can belong to a shift that started the evening before.
    defaults = default_shift_profiles([user])
    entries = attendance_entries(
        {
            **scope,
            'date': {
                '$gte': (first_day - timedelta(days=1)).isoformat(),
                '$lte': today.isoformat(),
            },
        },
        leaves,
        defaults,
        {'$gte': previous_day.isoformat(), '$lte': today.isoformat()},
    )
    counts = {
        day.isoformat(): {'date': day.isoformat(), 'check_ins': 0, 'check_outs': 0}
        for day in dates(first_day, today)
    }
    for _, punch in entries:
        if not punch:
            continue
        for field, counter in (('check_in', 'check_ins'), ('check_out', 'check_outs')):
            stamp = parse_dt(punch.get(field))
            if stamp and stamp <= current:
                day = stamp.astimezone(config.TZ).date().isoformat()
                if day in counts:
                    counts[day][counter] += 1

    summary = select_today_attendance(entries, leaves, current).get(user_id)
    return {
        'date': today.isoformat(),
        'days': list(counts.values()),
        'today': summary
        or {
            'status': 'not_scheduled',
            'shift_name': None,
            'check_in': None,
            'check_out': None,
        },
    }


def report(user, month, live=False):
    start, end = month_range(month)
    closed = store.db.months.find_one({'_id': month, 'locked': True})
    if closed and not live:
        ids = visible_ids(user)
        rows = [r for r in closed['rows'] if ids is None or r['user_id'] in ids]
    else:
        rows = []
        scope = scoped_query(user)
        query = {**scope, 'date': {'$gte': start, '$lte': end}}
        people_scope = {'_id': scope['user_id']} if scope else {}
        users = {
            u['_id']: u
            for u in store.db.users.find(
                people_scope,
                {
                    'name': 1,
                    'code': 1,
                    'active': 1,
                    'joined_date': 1,
                    'default_shift_id': 1,
                    'default_shift_from': 1,
                    'deleted_at': 1,
                },
            )
        }
        approved = list(
            store.db.requests.find(
                {
                    **scope,
                    'status': 'approved',
                    'start_date': {'$lte': end},
                    'end_date': {'$gte': start},
                }
            )
        )
        approved_by_user = defaultdict(list)
        for request in approved:
            approved_by_user[request['user_id']].append(request)
        current = store.now()
        today = current.astimezone(config.TZ).date().isoformat()
        defaults = default_shift_profiles(users.values()) if start <= today <= end else {}
        for a, record in attendance_entries(
            query, approved, defaults, {'$gte': today, '$lte': today}
        ):
            employee = users.get(a['user_id'], {})
            deleted_at = parse_dt(employee.get('deleted_at'))
            if (
                not record
                and deleted_at
                and a['date'] > deleted_at.astimezone(config.TZ).date().isoformat()
            ):
                continue
            requests = [
                r
                for r in approved_by_user.get(a['user_id'], ())
                if r['start_date'] <= a['date'] <= r['end_date']
            ]
            rows.append(
                {
                    **a,
                    **calculate(a, record, requests, current),
                    'employee_name': employee.get('name', 'Đã nghỉ việc'),
                    'employee_code': employee.get('code', ''),
                    'source': (record or {}).get('source', ''),
                    'holiday': a.get('holiday', ''),
                }
            )
    return {
        'month': month,
        'locked': bool(closed),
        'locked_at': (closed or {}).get('locked_at'),
        'rows': rows,
        'totals': {
            key: sum(r.get(key, 0) for r in rows)
            for key in [
                'planned_minutes',
                'worked_minutes',
                'credited_minutes',
                'paid_leave_minutes',
                'late_minutes',
                'early_minutes',
                'overtime_minutes',
            ]
        },
    }


def check_face_shift(assignment, current):
    start, end, _ = bounds(assignment['date'], assignment['shift'])
    if not start <= current < end:
        raise HTTPException(409, 'Chỉ được chấm công trong giờ của ca làm việc')
    existing = store.db.attendance.find_one({'assignment_id': assignment['_id']})
    if existing:
        checked_at = parse_dt(existing.get('check_in') or existing.get('check_out'))
        if checked_at:
            timestamp = checked_at.astimezone(config.TZ).strftime('%H:%M:%S %d/%m/%Y')
            raise HTTPException(409, f'Bạn đã chấm công rồi lúc {timestamp}')
        raise HTTPException(409, 'Ca này đã có bản ghi chấm công')


@serialized
def punch(user, assignment_id, action, source='manual'):
    if user['role'] == 'admin':
        raise HTTPException(403, 'Tài khoản quản trị không chấm công')
    assignment = get('assignments', assignment_id)
    if assignment['user_id'] != user['_id']:
        raise HTTPException(403, 'Bạn chỉ được chấm công cho chính mình')
    check_open(assignment['date'])
    start, end, _ = bounds(assignment['date'], assignment['shift'])
    current = store.now()
    if source == 'face':
        check_face_shift(assignment, current)
    elif not start - timedelta(hours=2) <= current <= end + timedelta(hours=8):
        raise HTTPException(
            409,
            'Ngoài khung chấm công của ca (trước ca 2 giờ, sau ca 8 giờ). Hãy gửi đơn bổ sung công',
        )
    existing = store.db.attendance.find_one({'assignment_id': assignment_id})
    if action == 'in':
        if existing:
            raise HTTPException(409, 'Ca này đã có lượt vào')
        record = {
            '_id': store.uid(),
            'assignment_id': assignment_id,
            'user_id': user['_id'],
            'date': assignment['date'],
            'check_in': current,
            'check_out': None,
            'source': source,
        }
        if source == 'face':
            record['single_scan'] = True
        store.db.attendance.insert_one(record)
    else:
        if not existing or not existing.get('check_in'):
            raise HTTPException(409, 'Chưa có lượt vào. Hãy gửi đơn bổ sung công')
        result = store.db.attendance.update_one(
            {'_id': existing['_id'], 'check_out': None},
            {'$set': {'check_out': current, 'out_source': source}},
        )
        if not result.modified_count:
            raise HTTPException(409, 'Ca này đã có lượt ra')
        record = store.db.attendance.find_one({'_id': existing['_id']})
    audit(user, 'attendance.' + action, assignment_id, store.public(existing), store.public(record))
    return store.public(record)
