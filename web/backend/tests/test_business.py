from datetime import datetime, timedelta, timezone
from io import BytesIO
import pytest
from openpyxl import load_workbook
from fastapi import HTTPException
from app import database as store, config
from app.calculations import CHECKOUT_WINDOW, bounds, calculate
from app.security import audit
from app.services import punch


def post(client, url, data):
    r = client.post('/api' + url, json=data)
    assert r.status_code < 300, r.text
    return r.json()


def today():
    return store.now().astimezone(config.TZ).date().isoformat()


def shift_payload(**kw):
    return {
        'name': 'Test shift',
        'start': '08:00',
        'end': '17:00',
        'break_start': '12:00',
        'break_end': '13:00',
        'grace_minutes': 5,
        'color': '#123456',
        'active': True,
        **kw,
    }


def request_payload(**kw):
    return {
        'type': 'leave',
        'start_date': today(),
        'end_date': today(),
        'reason': 'Lý do kiểm thử hợp lệ',
        'paid': True,
        'leave_hours': 8,
        **kw,
    }


def own_assignment(username='employee', day=None):
    return store.db.assignments.find_one({'user_id': 'user-' + username, 'date': day or today()})


def at_work(monkeypatch, assignment):
    start, end, _ = bounds(assignment['date'], assignment['shift'])
    monkeypatch.setattr(store, 'now', lambda: start + timedelta(minutes=10))
    return start, end


def test_login_cookie_and_csrf(client, login):
    response = client.post('/api/auth/login', json={'username': 'employee', 'password': 'wrong'})
    assert response.status_code == 401
    login('employee')
    assert (
        'HttpOnly'
        in client.post(
            '/api/auth/login', json={'username': 'employee', 'password': 'TestPassword@123'}
        ).headers['set-cookie']
    )
    client.headers.pop('X-CSRF-Token')
    assert client.post('/api/auth/logout').status_code == 403
    assert 'password_hash' not in client.get('/api/auth/me').text


def test_employee_scope_and_admin_guards(client, login):
    login('employee')
    assert len(client.get('/api/users').json()) == 1
    assert client.get('/api/audit').status_code == 403
    assert client.post('/api/departments', json={'name': 'Illegal'}).status_code == 403
    rows = client.get('/api/reports', params={'month': today()[:7]}).json()['rows']
    assert all(x['user_id'] == 'user-employee' for x in rows)
    other = own_assignment('hr')
    assert (
        client.post(
            '/api/attendance/punch', json={'assignment_id': other['_id'], 'action': 'in'}
        ).status_code
        == 403
    )


def test_manager_scope(client, login):
    login('manager')
    ids = [x['id'] for x in client.get('/api/users').json()]
    assert 'user-employee' in ids and 'user-tuan' not in ids
    assert client.get('/api/departments').status_code == 403
    labels = client.get('/api/departments/labels').json()
    assert labels and all(set(label) == {'id', 'name'} for label in labels)
    assert {label['id'] for label in labels} == {
        store.db.users.find_one({'_id': 'user-employee'})['department_id']
    }
    assert (
        client.post(
            '/api/assignments',
            json={
                'user_ids': ['user-tuan'],
                'shift_id': 'shift-office',
                'start_date': today(),
                'end_date': today(),
                'weekdays': list(range(7)),
            },
        ).status_code
        == 403
    )
    for reviewer in ('hr', 'admin'):
        login(reviewer)
        assert client.get('/api/departments').status_code == 200


def test_manager_personal_attendance_excludes_team_punches_and_counts_local_dates(
    client, login, monkeypatch
):
    current = datetime(2026, 11, 1, 5, tzinfo=config.TZ)
    monkeypatch.setattr(store, 'now', lambda: current)
    login('manager')
    manager_id = 'user-manager'
    day = current.date().isoformat()
    previous_day = '2026-10-31'
    store.db.users.update_one({'_id': manager_id}, {'$set': {'joined_date': previous_day}})
    store.db.assignments.delete_many({'user_id': manager_id, 'date': {'$in': [day, previous_day]}})
    store.db.attendance.delete_many({'user_id': manager_id})
    night = store.db.shifts.find_one({'_id': 'shift-night'})
    start, end, _ = bounds(previous_day, night)

    def punch_for(user_id):
        return {
            '_id': store.uid(),
            'assignment_id': f'kiosk:{user_id}:{previous_day}:shift-night',
            'user_id': user_id,
            'date': previous_day,
            'shift_id': 'shift-night',
            'shift': store.public(night),
            'check_in': start,
            'check_out': None,
            'source': 'face',
            'kiosk_status': 'on_time',
        }

    def read():
        response = client.get('/api/attendance/personal')
        assert response.status_code == 200, response.text
        return response.json()

    coworker = {**punch_for('user-employee'), 'check_out': current}
    store.db.attendance.insert_one(coworker)
    personal = read()
    assert personal['today']['status'] == 'scheduled'
    assert personal['today']['shift_name'] == 'Hành chính'
    assert personal['today']['check_in'] is None
    assert len(personal['days']) == 7
    assert all(d['check_ins'] == d['check_outs'] == 0 for d in personal['days'])

    manager_punch = punch_for(manager_id)
    store.db.attendance.insert_one(manager_punch)
    working = read()['today']
    assert working['status'] == 'working' and working['check_out'] is None
    assert datetime.fromisoformat(working['check_in']) == start
    current = end
    assert read()['today']['status'] == 'pending_checkout'
    current = end + CHECKOUT_WINDOW
    assert read()['today']['status'] == 'missing_out'

    checkout = end + timedelta(minutes=10)
    store.db.attendance.update_one({'_id': manager_punch['_id']}, {'$set': {'check_out': checkout}})
    personal = read()
    assert personal['date'] == day
    assert personal['today']['status'] == 'checked_out'
    assert datetime.fromisoformat(personal['today']['check_out']) == checkout
    assert personal['days'][-2:] == [
        {'date': previous_day, 'check_ins': 1, 'check_outs': 0},
        {'date': day, 'check_ins': 0, 'check_outs': 1},
    ]

    store.db.attendance.delete_one({'_id': manager_punch['_id']})
    assert read()['today']['status'] == 'scheduled'
    login('employee')
    assert client.get('/api/attendance/personal').status_code == 403


def test_employee_default_shift_is_saved_and_used_without_a_dated_assignment(
    client, login, monkeypatch
):
    current = datetime(2026, 11, 30, 9, 0, tzinfo=config.TZ)
    monkeypatch.setattr(store, 'now', lambda: current)
    login('admin')
    shift = post(
        client, '/shifts', shift_payload(name='Ca của nhân viên mới', start='10:00', weekdays=[0])
    )
    body = {
        'name': 'Nhân viên ca mặc định',
        'username': 'defaultshift',
        'password': 'TestPassword@123',
        'joined_date': '2026-11-30',
        'default_shift_id': shift['id'],
    }
    implicit = {key: value for key, value in body.items() if key != 'default_shift_id'}
    assert (
        post(client, '/users', {**implicit, 'username': 'morningstarter'})['default_shift_id']
        == 'shift-office'
    )
    shifts = client.get('/api/shifts').json()
    assert [row['id'] for row in shifts if row['is_default']] == ['shift-office']
    assert (
        client.post('/api/users', json={**body, 'default_shift_id': 'missing'}).status_code == 422
    )
    person = post(client, '/users', body)
    assert person['default_shift_id'] == shift['id']
    assert person['default_shift_from'] == '2026-11-30'
    assert store.db.assignments.count_documents({'user_id': person['id']}) == 0

    url = '/api/users/' + person['id']
    edit = {
        key: value for key, value in body.items() if key not in {'password', 'default_shift_id'}
    }
    edit.update(code=person['code'], title='Kỹ thuật')
    updated = client.put(url, json=edit)
    assert updated.status_code == 200, updated.text
    assert updated.json()['default_shift_id'] == shift['id']

    def current_status():
        users = client.get('/api/users?include_attendance=true').json()
        return next(u['attendance_today'] for u in users if u['id'] == person['id'])

    assert current_status() == 'scheduled'
    current = current.replace(hour=10)
    assert current_status() == 'not_checked_in'
    reports = client.get('/api/dashboard?month=2026-11').json()
    today_row = next(row for row in reports['today_rows'] if row['user_id'] == person['id'])
    assert today_row['shift_id'] == shift['id'] and today_row['status'] == 'not_checked_in'
    current = current.replace(hour=17)
    assert current_status() == 'absent'
    current += timedelta(days=1)
    login('admin')
    assert current_status() == 'not_scheduled'

    cleared = client.put(url, json={**edit, 'default_shift_id': None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()['default_shift_id'] == 'shift-office'
    assert cleared.json()['default_shift_from'] == current.date().isoformat()


def test_employee_list_attendance_uses_punches_and_overnight_shifts(client, login, monkeypatch):
    local_now = datetime(2026, 11, 1, 4, tzinfo=config.TZ)
    monkeypatch.setattr(store, 'now', lambda: local_now)
    login('manager')
    night = store.db.shifts.find_one({'_id': 'shift-night'})
    previous_day = '2026-10-31'
    store.db.users.update_one({'_id': 'user-manager'}, {'$set': {'joined_date': previous_day}})
    store.db.assignments.delete_many(
        {
            'user_id': 'user-manager',
            'date': {'$in': [previous_day, local_now.date().isoformat()]},
        }
    )
    start, end, _ = bounds(previous_day, night)
    for username, checkout in [('employee', None), ('linh', local_now - timedelta(hours=1))]:
        user_id = 'user-' + username
        store.db.attendance.insert_one(
            {
                '_id': store.uid(),
                'assignment_id': f'kiosk:{user_id}:{previous_day}:shift-night',
                'user_id': user_id,
                'date': previous_day,
                'shift_id': 'shift-night',
                'shift': store.public(night),
                'check_in': start,
                'check_out': checkout,
                'source': 'face',
                'kiosk_status': 'on_time',
            }
        )

    assert all('attendance_today' not in row for row in client.get('/api/users').json())
    response = client.get('/api/users', params={'include_attendance': True})
    assert response.status_code == 200, response.text
    statuses = {row['id']: row['attendance_today'] for row in response.json()}
    assert statuses == {
        'user-employee': 'working',
        'user-linh': 'checked_out',
        'user-manager': 'scheduled',
    }
    monkeypatch.setattr(store, 'now', lambda: end + timedelta(seconds=1))
    rows = client.get('/api/users', params={'include_attendance': True}).json()
    assert (
        next(row for row in rows if row['id'] == 'user-employee')['attendance_today']
        == 'pending_checkout'
    )
    monkeypatch.setattr(store, 'now', lambda: end + CHECKOUT_WINDOW)
    rows = client.get('/api/users', params={'include_attendance': True}).json()
    assert (
        next(row for row in rows if row['id'] == 'user-employee')['attendance_today']
        == 'missing_out'
    )


def test_missing_check_in_agrees_on_dashboard_and_employee_list(client, login, monkeypatch):
    assignment = own_assignment()
    day = assignment['date']
    start, end, _ = bounds(day, assignment['shift'])
    monkeypatch.setattr(store, 'now', lambda: start - timedelta(minutes=1))
    login('admin')
    store.db.requests.insert_one(
        {
            '_id': 'leave-today',
            'user_id': 'user-hr',
            'type': 'leave',
            'status': 'approved',
            'start_date': day,
            'end_date': day,
            'paid': True,
            'leave_hours': 8,
        }
    )

    for current, expected in (
        (start - timedelta(seconds=1), 'scheduled'),
        (start, 'not_checked_in'),
        (end, 'absent'),
    ):
        monkeypatch.setattr(store, 'now', lambda: current)
        dashboard = client.get('/api/dashboard', params={'month': day[:7]})
        people = client.get('/api/users', params={'include_attendance': True})
        assert dashboard.status_code == people.status_code == 200
        rows = {row['user_id']: row['status'] for row in dashboard.json()['today_rows']}
        statuses = {row['id']: row['attendance_today'] for row in people.json()}
        assert rows['user-employee'] == statuses['user-employee'] == expected
        assert rows['user-hr'] == statuses['user-hr'] == 'leave'


def test_create_edit_lock_user(client, login):
    login()
    department = post(client, '/departments', {'name': 'Phòng kiểm thử', 'description': 'QA'})
    body = {
        'code': 'NV099',
        'name': 'Test Person',
        'username': 'tester',
        'password': 'NewPassword@123',
        'role': 'employee',
        'department_id': department['id'],
        'joined_date': today(),
        'active': True,
    }
    u = post(client, '/users', body)
    assert 'password_hash' not in u and 'password' not in u
    assert client.delete('/api/departments/' + department['id']).status_code == 409
    body['code'] = u['code']
    body['active'] = False
    body.pop('password')
    assert client.put('/api/users/' + u['id'], json=body).status_code == 200
    assert (
        client.post(
            '/api/auth/login', json={'username': 'tester', 'password': 'NewPassword@123'}
        ).status_code
        == 401
    )


def test_create_user_assigns_next_nv_code_and_explains_username_errors(client, login):
    login('admin')
    body = {
        'name': 'Nguyễn Văn Mẫu',
        'username': 'Nguyễn Văn Mẫu',
        'password': 'NewPassword@123',
        'joined_date': today(),
    }
    invalid = client.post('/api/users', json=body)
    assert invalid.status_code == 422
    assert 'chữ không dấu' in invalid.json()['detail'][0]['msg']

    first = post(client, '/users', {**body, 'username': 'mau1'})
    assert first['code'] == 'NV007'
    assert first['name'] == body['name']

    store.db.users.update_one({'_id': 'user-tuan'}, {'$set': {'code': 'nv0999', 'active': False}})
    second = post(client, '/users', {**body, 'username': 'mau2', 'code': 'NV9999'})
    assert second['code'] == 'NV1000'
    duplicate = client.post('/api/users', json={**body, 'username': 'MAU2'})
    assert duplicate.status_code == 409
    assert duplicate.json()['detail'] == 'Tên đăng nhập này đã được sử dụng.'
    assert post(client, '/users', {**body, 'username': 'mau3'})['code'] == 'NV1001'


def test_audit_details_keep_safe_fields_and_resolve_old_demo_records(client, login):
    login('admin')
    actor = store.db.users.find_one({'_id': 'user-admin'})
    attendance = store.db.attendance.find_one({'check_out': {'$ne': None}})
    audit(
        actor,
        'user.update',
        'user-employee',
        before={'profile': {'name': 'Tên cũ', 'password_hash': 'private'}},
        after={'profile': {'name': 'Tên mới', 'vectors': [[1, 0]]}, 'password_changed': True},
    )
    written = store.db.audit.find_one({'action': 'user.update'})
    assert written['before'] == {'profile': {'name': 'Tên cũ'}}
    assert written['after'] == {'profile': {'name': 'Tên mới'}, 'password_changed': True}
    store.db.audit.insert_one(
        {
            '_id': 'legacy-demo',
            'action': 'demo.attendance',
            'target': attendance['_id'],
            'actor_name': actor['name'],
            'created_at': store.now(),
            'before': {
                'check_out': attendance['check_out'],
                'metadata': [{'Token': 'private', 'note': 'Giờ cũ'}],
            },
            'after': {'check_out': attendance['check_out'] + timedelta(minutes=10)},
        }
    )
    response = client.get('/api/audit')
    assert response.status_code == 200, response.text
    entry = next(row for row in response.json() if row['id'] == 'legacy-demo')
    assert entry['subject'] == {'user_id': attendance['user_id'], 'date': attendance['date']}
    assert entry['before']['metadata'] == [{'note': 'Giờ cũ'}]
    assert entry['before']['check_out'] != entry['after']['check_out']


def test_hr_cannot_escalate(client, login):
    login('hr')
    b = {
        'code': 'NV100',
        'name': 'Admin clone',
        'username': 'clone',
        'password': 'NewPassword@123',
        'role': 'admin',
        'joined_date': today(),
    }
    assert client.post('/api/users', json=b).status_code == 403


def test_shift_list_shows_only_the_profile_shift_to_employees_and_managers(client, login):
    def listed_shifts():
        response = client.get('/api/shifts')
        assert response.status_code == 200, response.text
        return [shift['id'] for shift in response.json()]

    login('employee')
    assert listed_shifts() == ['shift-office']
    login('manager')
    assert listed_shifts() == ['shift-office']

    login('admin')
    extra = post(client, '/shifts', shift_payload(name='Ca riêng nhân viên'))
    assert set(listed_shifts()) == {'shift-office', 'shift-night', extra['id']}
    for username, shift_id in (('employee', extra['id']), ('manager', 'shift-night')):
        person = store.db.users.find_one({'_id': 'user-' + username})
        values = {
            key: person[key]
            for key in ('code', 'name', 'username', 'role', 'department_id', 'joined_date')
        }
        response = client.put(
            '/api/users/' + person['_id'], json={**values, 'default_shift_id': shift_id}
        )
        assert response.status_code == 200, response.text

    login('employee')
    assert listed_shifts() == [extra['id']]
    login('manager')
    assert listed_shifts() == ['shift-night']
    login('hr')
    assert set(listed_shifts()) == {'shift-office', 'shift-night', extra['id']}


def test_shift_validation_and_snapshot(client, login):
    login()
    assert client.post('/api/shifts', json=shift_payload(end='08:00')).status_code == 422
    assert client.post('/api/shifts', json=shift_payload(break_end='20:00')).status_code == 422
    old = own_assignment()['shift']['start']
    assert (
        client.put(
            '/api/shifts/shift-office', json=shift_payload(name='Hành chính', start='09:00')
        ).status_code
        == 200
    )
    assert own_assignment()['shift']['start'] == old


def test_duplicate_schedule_no_partial_insert(client, login):
    login()
    before = store.db.assignments.count_documents({})
    assert (
        client.post(
            '/api/assignments',
            json={
                'user_ids': ['user-employee', 'user-linh'],
                'shift_id': 'shift-office',
                'start_date': today(),
                'end_date': today(),
                'weekdays': list(range(7)),
            },
        ).status_code
        == 409
    )
    assert store.db.assignments.count_documents({}) == before


def test_assign_and_delete(client, login):
    login()
    day = (store.now().astimezone(config.TZ).date() + timedelta(days=20)).isoformat()
    post(
        client,
        '/assignments',
        {
            'user_ids': ['user-employee'],
            'shift_id': 'shift-night',
            'start_date': day,
            'end_date': day,
            'weekdays': list(range(7)),
        },
    )
    a = own_assignment(day=day)
    assert a['shift']['end'] == '06:00:00'
    assert client.delete('/api/assignments/' + a['_id']).status_code == 200


def test_punch_duplicate_checkout(client, login, monkeypatch):
    a = own_assignment()
    start, end = at_work(monkeypatch, a)
    login('employee')
    employee = store.db.users.find_one({'_id': a['user_id']})
    for action in ('in', 'out'):
        assert (
            client.post(
                '/api/attendance/punch', json={'assignment_id': a['_id'], 'action': action}
            ).status_code
            == 403
        )

    def reject(action):
        with pytest.raises(HTTPException) as error:
            punch(employee, a['_id'], action)
        assert error.value.status_code == 409

    reject('out')
    punch(employee, a['_id'], 'in')
    reject('in')
    monkeypatch.setattr(store, 'now', lambda: end)
    punch(employee, a['_id'], 'out')
    reject('out')
    r = client.get('/api/reports', params={'month': today()[:7]}).json()
    row = next(r for r in r['rows'] if r['date'] == today())
    assert row['worked_minutes'] == 470 and row['late_minutes'] == 10


def test_request_review_no_self(client, login):
    login('employee')
    r = post(client, '/requests', request_payload())
    assert (
        client.post(
            '/api/requests/' + r['id'] + '/decision', json={'status': 'approved', 'note': 'Đồng ý'}
        ).status_code
        == 403
    )
    login('hr')
    post(
        client,
        '/requests/' + r['id'] + '/decision',
        {'status': 'approved', 'note': 'Đồng ý nghỉ phép'},
    )
    assert (
        client.post(
            '/api/requests/' + r['id'] + '/decision',
            json={'status': 'approved', 'note': 'Duyệt lại'},
        ).status_code
        == 409
    )
    login('employee')
    report = client.get('/api/reports', params={'month': today()[:7]}).json()
    assert next(x for x in report['rows'] if x['date'] == today())['paid_leave_minutes'] == 480


def test_leave_without_personal_assignment_can_be_approved_and_reported(client, login):
    assignment = own_assignment()
    day = assignment['date']
    store.db.assignments.delete_one({'_id': assignment['_id']})
    login('employee')
    leave = post(client, '/requests', request_payload(start_date=day, end_date=day, reason='không'))
    assert leave['status'] == 'pending'
    assert (
        client.post('/api/requests', json=request_payload(start_date=day, end_date=day)).status_code
        == 409
    )
    assert (
        client.post(
            '/api/requests', json=request_payload(type='remote', start_date=day, end_date=day)
        ).status_code
        == 409
    )

    login('hr')
    approved = post(
        client,
        '/requests/' + leave['id'] + '/decision',
        {'status': 'approved', 'note': 'Đồng ý nghỉ phép'},
    )
    assert approved['status'] == 'approved'
    assert own_assignment(day=day) is None
    login('employee')
    report_response = client.get('/api/reports', params={'month': day[:7]})
    assert report_response.status_code == 200, report_response.text
    rows = [row for row in report_response.json()['rows'] if row['date'] == day]
    assert len(rows) == 1
    assert rows[0]['status'] == 'leave'
    assert rows[0]['shift_id'] == 'shift-office'
    assert rows[0]['paid_leave_minutes'] == 480
    employees = client.get('/api/users', params={'include_attendance': True})
    assert employees.json()[0]['attendance_today'] == 'leave'

    store.db.assignments.insert_one(assignment)
    rows = client.get('/api/reports', params={'month': day[:7]}).json()['rows']
    assert [row['id'] for row in rows if row['date'] == day] == [assignment['_id']]


def test_request_list_is_personal_and_review_is_separate(client, login):
    month = {'month': today()[:7]}
    roles = ('manager', 'employee', 'hr', 'admin')
    own_ids = {}
    for username in roles:
        login(username)
        own_ids[username] = post(client, '/requests', request_payload())['id']

    decision = {'status': 'approved', 'note': 'Đồng ý nghỉ phép'}
    for username in roles:
        user = login(username)
        own = client.get('/api/requests', params=month).json()
        assert own_ids[username] in {row['id'] for row in own}
        assert {row['user_id'] for row in own} == {user['id']}
        dashboard = client.get('/api/dashboard', params=month).json()
        assert dashboard['pending_requests'] == store.db.requests.count_documents(
            {'user_id': user['id'], 'status': 'pending'}
        )
        queue = client.get('/api/requests/review', params=month)
        if username in ('hr', 'admin'):
            assert queue.status_code == 200
            assert {row['id'] for row in queue.json()}.issuperset(
                request_id for name, request_id in own_ids.items() if name != username
            )
            assert all(row['user_id'] != user['id'] for row in queue.json())
        else:
            assert queue.status_code == 403
            assert (
                client.post(f"/api/requests/{own_ids['hr']}/decision", json=decision).status_code
                == 403
            )
        assert (
            client.post(f"/api/requests/{own_ids[username]}/decision", json=decision).status_code
            == 403
        )

    login('manager')
    assert (
        client.post(f"/api/requests/{own_ids['employee']}/decision", json=decision).status_code
        == 403
    )
    login('admin')
    assert (
        post(client, f"/requests/{own_ids['manager']}/decision", decision)['status'] == 'approved'
    )


def test_cancel_pending(client, login):
    login('employee')
    r = post(client, '/requests', request_payload())
    post(client, '/requests/' + r['id'] + '/cancel', {})
    assert client.post('/api/requests/' + r['id'] + '/cancel').status_code == 409


def test_correction_with_audit(client, login):
    a = store.db.assignments.find_one({'user_id': 'user-employee', 'date': {'$lt': today()}})
    start, end, _ = bounds(a['date'], a['shift'])
    login('employee')
    r = post(
        client,
        '/requests',
        request_payload(
            type='correction',
            start_date=a['date'],
            end_date=a['date'],
            check_in=start.isoformat(),
            check_out=end.isoformat(),
        ),
    )
    login('hr')
    post(
        client,
        '/requests/' + r['id'] + '/decision',
        {'status': 'approved', 'note': 'Đã xác minh quên chấm công'},
    )
    punch = store.db.attendance.find_one({'assignment_id': a['_id']})
    assert punch['source'] == 'correction'
    assert store.db.audit.count_documents({'action': 'attendance.correct'}) == 1


def test_close_reopen_and_snapshot(client, login):
    login('hr')
    month = (
        store.now().astimezone(config.TZ).date().replace(day=1) - timedelta(days=1)
    ).isoformat()[:7]
    post(client, '/reports/' + month + '/close', {'reason': 'Đã kiểm tra bảng công tháng'})
    r = client.get('/api/reports', params={'month': month}).json()
    assert r['locked']
    a = store.db.assignments.find_one({'date': {'$regex': '^' + month}})
    assert client.delete('/api/assignments/' + a['_id']).status_code == 409
    login('employee')
    assert (
        client.post(
            '/api/requests', json=request_payload(start_date=month + '-02', end_date=month + '-02')
        ).status_code
        == 409
    )
    login('hr')
    post(client, '/reports/' + month + '/reopen', {'reason': 'Cần kiểm tra lại dữ liệu công'})
    assert not client.get('/api/reports', params={'month': month}).json()['locked']


def test_cannot_close_current_month(client, login):
    login('hr')
    assert (
        client.post(
            '/api/reports/' + today()[:7] + '/close', json={'reason': 'Kiểm tra chốt công'}
        ).status_code
        == 409
    )


def test_export_is_real_xlsx_and_formula_safe(client, login):
    login()
    store.db.users.update_one({'_id': 'user-employee'}, {'$set': {'name': '=1+1'}})
    r = client.get('/api/reports/export', params={'month': today()[:7]})
    assert r.status_code == 200 and r.content[:2] == b'PK'
    ws = load_workbook(BytesIO(r.content)).active
    matches = [cell for row in ws for cell in row if cell.value == '=1+1']
    assert matches and all(cell.data_type == 's' for cell in matches)


def test_untrusted_origin_and_password_change(client, login):
    login('employee')
    assert (
        client.post('/api/auth/logout', headers={'Origin': 'https://evil.example'}).status_code
        == 403
    )
    post(
        client,
        '/auth/password',
        {'current_password': 'TestPassword@123', 'new_password': 'AnotherPassword@123'},
    )
    assert client.get('/api/auth/me').status_code == 401
    assert (
        client.post(
            '/api/auth/login', json={'username': 'employee', 'password': 'AnotherPassword@123'}
        ).status_code
        == 200
    )


def test_eight_character_passwords_work_for_create_edit_and_change(client, login):
    login('admin')
    details = {'name': 'Nhân viên mẫu', 'username': 'boundarypass', 'joined_date': today()}
    assert client.post('/api/users', json={**details, 'password': 'Short@1'}).status_code == 422
    created = post(client, '/users', {**details, 'password': 'Start@18'})
    credentials = {'username': details['username']}
    assert (
        client.post('/api/auth/login', json={**credentials, 'password': 'Start@18'}).status_code
        == 200
    )

    login('admin')
    path = '/api/users/' + created['id']
    update = {**details, 'code': created['code']}
    assert client.put(path, json={**update, 'password': 'Short@1'}).status_code == 422
    assert client.put(path, json={**update, 'password': 'Next@128'}).status_code == 200
    response = client.post('/api/auth/login', json={**credentials, 'password': 'Next@128'})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf']
    change = {'current_password': 'Next@128'}
    assert (
        client.post('/api/auth/password', json={**change, 'new_password': 'Short@1'}).status_code
        == 422
    )
    post(client, '/auth/password', {**change, 'new_password': 'Last@128'})
    assert (
        client.post('/api/auth/login', json={**credentials, 'password': 'Last@128'}).status_code
        == 200
    )


def test_calculation_night_break_overlap_and_approved_ot():
    a = {
        'date': '2026-10-01',
        'shift': {
            'start': '22:00',
            'end': '06:00',
            'break_start': '02:00',
            'break_end': '02:30',
            'grace_minutes': 5,
        },
    }
    start, end, _ = bounds(a['date'], a['shift'])
    p = {'check_in': start, 'check_out': end + timedelta(hours=2)}
    r = calculate(a, p, [], end + timedelta(hours=3))
    assert r['worked_minutes'] == 450 and r['overtime_minutes'] == 0
    approval = {'type': 'overtime', 'check_in': end, 'check_out': end + timedelta(hours=1)}
    assert calculate(a, p, [approval], end + timedelta(hours=3))['overtime_minutes'] == 60
    p = {'check_in': start, 'check_out': start + timedelta(hours=3)}
    assert calculate(a, p, [], end)['worked_minutes'] == 180


def test_fractional_leave_does_not_double_count_work():
    a = {
        'date': '2026-10-01',
        'shift': {
            'start': '08:00',
            'end': '17:00',
            'break_start': '12:00',
            'break_end': '13:00',
            'grace_minutes': 5,
        },
    }
    start, end, _ = bounds(a['date'], a['shift'])
    r = calculate(
        a,
        {'check_in': start, 'check_out': end},
        [{'type': 'leave', 'paid': True, 'leave_hours': 8}],
        end,
    )
    assert r['credited_minutes'] == 480 and r['paid_leave_minutes'] == 0


def test_overnight_conflict_with_next_day(client, login):
    login()
    day = store.now().astimezone(config.TZ).date() + timedelta(days=21)
    post(
        client,
        '/assignments',
        {
            'user_ids': ['user-employee'],
            'shift_id': 'shift-night',
            'start_date': str(day),
            'end_date': str(day),
            'weekdays': list(range(7)),
        },
    )
    early = post(
        client,
        '/shifts',
        shift_payload(
            name='Sáng sớm', start='05:00', end='12:00', break_start=None, break_end=None
        ),
    )
    nextday = str(day + timedelta(days=1))
    assert (
        client.post(
            '/api/assignments',
            json={
                'user_ids': ['user-employee'],
                'shift_id': early['id'],
                'start_date': nextday,
                'end_date': nextday,
                'weekdays': list(range(7)),
            },
        ).status_code
        == 409
    )


def test_locking_employee_revokes_existing_session(client, login):
    login('employee')
    cookie = client.cookies.get('facecam_session')
    login('admin')
    old = store.public(store.db.users.find_one({'_id': 'user-employee'}))
    allowed = {
        'code',
        'name',
        'username',
        'role',
        'department_id',
        'title',
        'phone',
        'joined_date',
        'active',
    }
    body = {k: v for k, v in old.items() if k in allowed}
    body['active'] = False
    assert client.put('/api/users/user-employee', json=body).status_code == 200
    client.cookies.clear()
    client.cookies.set('facecam_session', cookie)
    assert client.get('/api/auth/me').status_code == 401


def test_admin_can_remove_employee_without_losing_attendance_history(client, login, monkeypatch):
    current = store.now().astimezone(config.TZ).replace(hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(store, 'now', lambda: current)
    day = current.date().isoformat()
    employee_id = 'user-employee'
    url = '/api/users/' + employee_id
    assignment = own_assignment(day=day)
    start, _, _ = bounds(day, assignment['shift'])
    store.db.attendance.insert_one(
        {
            '_id': 'punch-for-removed-employee',
            'assignment_id': assignment['_id'],
            'user_id': employee_id,
            'date': day,
            'check_in': start,
            'check_out': current,
            'source': 'demo',
        }
    )
    future = store.db.assignments.find_one(
        {'user_id': employee_id, 'date': {'$gt': day}}, sort=[('date', 1)]
    )
    leave = store.db.requests.find_one({'user_id': employee_id})

    login('employee')
    cookie = client.cookies.get('facecam_session')
    assert client.delete(url).status_code == 403
    for username in ('hr', 'manager'):
        login(username)
        assert client.delete(url).status_code == 403

    login('admin')
    assert client.delete('/api/users/user-admin').status_code == 409
    assert client.delete('/api/users/user-manager').status_code == 409
    assert client.delete(url).status_code == 200
    assert client.delete(url).status_code == 200
    listed = client.get('/api/users?include_attendance=true').json()
    assert employee_id not in {person['id'] for person in listed}
    assert store.db.sessions.count_documents({'user_id': employee_id}) == 0

    employee = store.db.users.find_one({'_id': employee_id})
    assert employee['deleted_at'] and not employee['active']
    edit_fields = ('code', 'name', 'username', 'role', 'department_id', 'joined_date')
    assert client.put(url, json={key: employee[key] for key in edit_fields}).status_code == 404
    assert store.db.requests.find_one({'_id': leave['_id']}) == leave
    assert store.db.audit.count_documents({'action': 'user.delete', 'target': employee_id}) == 1
    audit_row = store.db.audit.find_one({'action': 'user.delete', 'target': employee_id})
    assert (
        audit_row['before']['name'] == employee['name']
        and 'password_hash' not in audit_row['before']
    )

    history = client.get('/api/reports', params={'month': day[:7]}).json()['rows']
    saved = next(row for row in history if row['id'] == assignment['_id'])
    assert saved['employee_name'] == employee['name'] and saved['check_out']
    future_report = client.get('/api/reports', params={'month': future['date'][:7]}).json()['rows']
    assert all(row['id'] != future['_id'] for row in future_report)

    client.cookies.clear()
    client.cookies.set('facecam_session', cookie)
    assert client.get('/api/auth/me').status_code == 401
    assert (
        client.post(
            '/api/auth/login', json={'username': 'employee', 'password': 'TestPassword@123'}
        ).status_code
        == 401
    )


def test_month_close_refuses_pending_requests_and_missing_out(client, login):
    login('admin')
    a = store.db.assignments.find_one({'date': {'$lt': today()[:7] + '-01'}})
    month = a['date'][:7]
    store.db.requests.insert_one(
        {
            '_id': 'pending-old',
            'user_id': a['user_id'],
            'type': 'leave',
            'start_date': a['date'],
            'end_date': a['date'],
            'status': 'pending',
        }
    )
    assert (
        client.post(
            '/api/reports/' + month + '/close', json={'reason': 'Kiểm tra dữ liệu'}
        ).status_code
        == 409
    )
    store.db.requests.delete_one({'_id': 'pending-old'})
    start, _, _ = bounds(a['date'], a['shift'])
    store.db.attendance.update_one(
        {'assignment_id': a['_id']}, {'$set': {'check_in': start, 'check_out': None}}, upsert=True
    )
    assert (
        client.post(
            '/api/reports/' + month + '/close', json={'reason': 'Kiểm tra dữ liệu'}
        ).status_code
        == 409
    )


def test_login_rate_limit(client, monkeypatch):
    current = store.now()
    monkeypatch.setattr(store, 'now', lambda: current)
    for _ in range(10):
        assert (
            client.post(
                '/api/auth/login', json={'username': 'missing', 'password': 'bad'}
            ).status_code
            == 401
        )
    assert (
        client.post('/api/auth/login', json={'username': 'missing', 'password': 'bad'}).status_code
        == 429
    )


def test_request_outside_manager_department_denied(client, login):
    login('tuan')
    r = post(client, '/requests', request_payload())
    login('manager')
    assert (
        client.post(
            '/api/requests/' + r['id'] + '/decision',
            json={'status': 'approved', 'note': 'Không được duyệt'},
        ).status_code
        == 403
    )
