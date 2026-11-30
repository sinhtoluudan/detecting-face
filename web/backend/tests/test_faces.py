import numpy as np
from datetime import datetime, timedelta
from unittest.mock import patch
import pytest
from app import database as store
from app import routes_face
from app.calculations import CHECKOUT_WINDOW, bounds
from app.face_service import normalize, match


def test_original_match_threshold_and_ambiguity():
    v = np.zeros(512)
    v[0] = 1
    assert np.linalg.norm(normalize(v)) == 1
    gallery = {'a': {'vectors': [v] * 5}, 'b': {'vectors': [v] * 5}}
    assert match(v, gallery)[0] is None
    del gallery['b']
    assert match(v, gallery)[0] == 'a'


def test_kiosk_without_personal_assignment(client, login, monkeypatch):
    day = store.now().astimezone(routes_face.config.TZ).date()
    shift = store.db.shifts.find_one({'_id': 'shift-office'})
    start, _, _ = bounds(day, shift)
    clock = [start + timedelta(minutes=10)]
    monkeypatch.setattr(store, 'now', lambda: clock[0])
    login('admin')
    monkeypatch.setattr(routes_face.config, 'FACECAM_KIOSK_KEY', 'test-device')
    assert not store.db.assignments.find_one({'user_id': 'user-admin'})
    legacy_profile = store.db.users.find_one({'_id': 'user-admin'})
    assert 'default_shift_id' not in legacy_profile
    assert routes_face.kiosk_slot(start + timedelta(hours=14), legacy_profile)[1:] == (
        None,
        'outside_shift',
    )
    vector = np.zeros(512, dtype=np.float32)
    vector[0] = 1
    store.db.face_profiles.insert_one(
        {'_id': 'user-admin', 'vectors': [vector.tolist()] * 5, 'regions': [], 'model': 'buffalo_l'}
    )
    monkeypatch.setattr(routes_face, 'extract', lambda image: (vector, {}, image))

    def scan(index, **mode):
        return client.post(
            '/api/faces/kiosk/punch',
            json={'image': str(index) * 40, **mode},
            headers={'X-FaceCam-Kiosk': 'test-device'},
        )

    def dashboard_attendance():
        response = client.get('/api/dashboard', params={'month': str(day)[:7]})
        assert response.status_code == 200, response.text
        return next(row for row in response.json()['today_rows'] if row['user_id'] == 'user-admin')

    check_in = clock[0].astimezone(routes_face.config.TZ)
    assert scan(1, action='out').status_code == 409
    for index in (1, 1, 2, 3):
        r = scan(index)
        assert r.status_code == 200, r.text
        assert r.json()['confirmed'] == (index == 3)
        clock[0] += timedelta(seconds=1)
    assert r.json()['status'] == 'on_time'
    person = store.db.users.find_one({'_id': 'user-admin'})
    assert r.json()['employee'] == {'name': person['name'], 'code': person['code']}
    assert datetime.fromisoformat(r.json()['check_in']) == check_in
    assert r.json()['check_out'] is None
    assert scan(4).status_code == 409
    working = dashboard_attendance()
    assert working['status'] == 'working'
    assert working['check_out'] is None

    # Checkout opens at shift end, without creating an outside-shift check-in.
    _, end, _ = bounds(day, shift)
    clock[0] = end - timedelta(seconds=1)
    early = scan(4, action='out')
    assert early.status_code == 409
    assert 'Chưa đến giờ' in early.json()['detail']
    clock[0] = end
    assert dashboard_attendance()['status'] == 'pending_checkout'
    check_out = clock[0].astimezone(routes_face.config.TZ)
    assert scan(4, action='out', attempt_id='a' * 32).json()['count'] == 1
    assert scan(4, action='out', attempt_id='a' * 32).json()['count'] == 1
    for index, count in ((5, 1), (6, 2), (7, 3)):
        r = scan(index, action='out', attempt_id='b' * 32)
        assert r.status_code == 200, r.text
        assert r.json()['count'] == count
    assert r.json()['action'] == 'out'
    assert datetime.fromisoformat(r.json()['check_in']) == check_in
    assert datetime.fromisoformat(r.json()['check_out']) == check_out
    assert scan(8, action='out').status_code == 409
    assert store.db.attendance.count_documents({'user_id': 'user-admin'}) == 1

    clock[0] = start + timedelta(hours=11)
    for i in (5, 6, 7):
        r = scan(i)
    assert r.json()['status'] == 'outside_shift'
    assert scan(8).status_code == 409
    clock[0] += timedelta(minutes=5)
    for i in (1, 2, 3):
        r = scan(i, action='out')
    assert r.json()['confirmed']
    rows = client.get('/api/reports', params={'month': str(day)[:7]}).json()['rows']
    mine = [r for r in rows if r['user_id'] == 'user-admin']
    assert {r['status'] for r in mine} == {'on_time', 'outside_shift'}
    assert len(mine) == 2
    assert all(r['check_in'] and r['check_out'] for r in mine)
    assert next(r for r in mine if r['status'] == 'outside_shift')['planned_minutes'] == 0
    assert client.get('/api/attendance/today').status_code == 200
    assert client.get('/api/faces/profiles').status_code == 200


def test_kiosk_uses_the_profile_shift_on_its_scheduled_days(client, monkeypatch):
    day = datetime(2026, 11, 30, 9, 0, tzinfo=routes_face.config.TZ)
    clock = day
    monkeypatch.setattr(store, 'now', lambda: clock)
    monkeypatch.setattr(routes_face.config, 'FACECAM_KIOSK_KEY', 'test-device')
    store.db.users.update_one(
        {'_id': 'user-admin'},
        {
            '$set': {
                'default_shift_id': 'shift-night',
                'default_shift_from': day.date().isoformat(),
            }
        },
    )
    vector = np.zeros(512, dtype=np.float32)
    vector[0] = 1
    store.db.face_profiles.insert_one(
        {'_id': 'user-admin', 'vectors': [vector.tolist()] * 5, 'regions': [], 'model': 'buffalo_l'}
    )
    monkeypatch.setattr(routes_face, 'extract', lambda image: (vector, {}, image))

    def scan(action='in'):
        for index in range(1, 4):
            response = client.post(
                '/api/faces/kiosk/punch',
                json={'image': str(index) * 40, 'action': action},
                headers={'X-FaceCam-Kiosk': 'test-device'},
            )
            assert response.status_code == 200, response.text
        assert response.json()['confirmed']
        return response.json()

    assert scan()['status'] == 'outside_shift'
    clock = day.replace(hour=22, minute=5)
    receipt = scan()
    assert receipt['shift_name'] == 'Ca đêm' and receipt['status'] == 'on_time'
    punch = store.db.attendance.find_one({'user_id': 'user-admin', 'shift_id': 'shift-night'})
    assert punch['date'] == day.date().isoformat()
    assert not store.db.assignments.find_one({'user_id': 'user-admin'})
    clock = (day + timedelta(days=1)).replace(hour=6)
    assert scan('out')['shift_name'] == 'Ca đêm'


def test_kiosk_cannot_finish_checkout_after_deadline(client, login, monkeypatch):
    day = store.now().astimezone(routes_face.config.TZ).date().isoformat()
    shift = store.db.shifts.find_one({'_id': 'shift-office'})
    start, end, _ = bounds(day, shift)
    deadline = end + CHECKOUT_WINDOW
    store.db.attendance.insert_one(
        {
            '_id': 'closing-shift',
            'assignment_id': 'closing-shift',
            'user_id': 'user-admin',
            'date': day,
            'shift_id': shift['_id'],
            'shift': store.public(shift),
            'check_in': start,
            'check_out': None,
            'source': 'face',
            'kiosk_status': 'on_time',
        }
    )
    clock = [deadline - timedelta(seconds=5)]
    monkeypatch.setattr(store, 'now', lambda: clock[0])
    login('admin')
    monkeypatch.setattr(routes_face.config, 'FACECAM_KIOSK_KEY', 'test-device')
    monkeypatch.setattr(routes_face, 'extract', lambda image: (None, {}, image))
    monkeypatch.setattr(routes_face, 'match', lambda *_args, **_kwargs: ('user-admin', None, None))

    def scan(index):
        return client.post(
            '/api/faces/kiosk/punch',
            json={'image': str(index) * 40, 'action': 'out'},
            headers={'X-FaceCam-Kiosk': 'test-device'},
        )

    assert scan(1).json()['count'] == 1
    assert scan(2).json()['count'] == 2
    clock[0] = deadline
    result = scan(3)
    assert result.status_code == 409
    assert 'Đã đóng giờ chấm tan ca' in result.json()['detail']
    assert store.db.attendance.find_one({'_id': 'closing-shift'})['check_out'] is None
    assert store.db.face_attempts.count_documents({'_id': 'kiosk'}) == 0
    rows = client.get('/api/reports', params={'month': day[:7]}).json()['rows']
    assert next(row for row in rows if row['user_id'] == 'user-admin')['status'] == 'missing_out'


@pytest.mark.parametrize(
    'timestamp,status,day',
    [
        ('2026-11-19 07:29:59', 'outside_shift', '2026-11-19'),
        ('2026-11-19 07:30:00', 'on_time', '2026-11-19'),
        ('2026-11-19 08:10:00', 'on_time', '2026-11-19'),
        ('2026-11-19 08:10:01', 'late', '2026-11-19'),
        ('2026-11-19 17:00:00', 'late', '2026-11-19'),
        ('2026-11-19 17:00:01', 'outside_shift', '2026-11-19'),
        ('2026-11-20 02:00:00', 'late', '2026-11-19'),
        ('2026-11-21 02:00:00', 'outside_shift', '2026-11-21'),
    ],
)
def test_shared_shift_windows(timestamp, status, day):
    shifts = [
        dict(_id='office', start='08:00', end='17:00', weekdays=[3]),
        dict(_id='night', start='22:00', end='06:00', weekdays=[3]),
    ]
    with patch.object(store, 'db') as db:
        db.shifts.find.return_value = shifts
        actual_day, _, actual_status = routes_face.kiosk_slot(
            datetime.fromisoformat(timestamp).replace(tzinfo=routes_face.config.TZ)
        )
        db.shifts.find.assert_called_once_with({'active': True})
    assert (actual_day, actual_status) == (day, status)


def test_face_enrollment_permission_and_consent(client, login, monkeypatch):
    for username in ('employee', 'manager'):
        login(username)
        assert client.get('/api/faces/profiles').status_code == 403
        assert (
            client.post(
                '/api/faces/user-employee/enroll', json={'image': 'x' * 40, 'consent': True}
            ).status_code
            == 403
        )
        assert (
            client.post(
                '/api/faces/user-employee/delete', json={'reason': 'Kiểm tra phân quyền'}
            ).status_code
            == 403
        )

    vector = np.zeros(512, dtype=np.float32)
    vector[0] = 1
    monkeypatch.setattr(routes_face, 'extract', lambda image: (vector, {}, image))
    for username in ('admin', 'hr'):
        store.db.face_profiles.insert_one({'_id': 'user-employee', 'vectors': [[1.0] * 512] * 5})
        actor = login(username)
        response = client.get('/api/faces/profiles')
        assert response.status_code == 200
        employee = next(
            row for row in response.json()['items'] if row['user_id'] == 'user-employee'
        )
        assert employee['samples'] == 5 and 'vectors' not in response.text
        assert (
            client.post(
                '/api/faces/user-employee/enroll', json={'image': 'x' * 40, 'consent': False}
            ).status_code
            == 422
        )
        saved = client.post(
            '/api/faces/user-employee/enroll', json={'image': 'x' * 40, 'consent': True}
        )
        assert saved.status_code == 200 and saved.json()['samples'] == 6
        removed = client.post(
            '/api/faces/user-employee/delete', json={'reason': 'Kiểm tra phân quyền'}
        )
        assert removed.status_code == 200
        assert not store.db.face_profiles.find_one({'_id': 'user-employee'})
        actions = store.db.audit.find({'actor_id': actor['id'], 'target': 'user-employee'})
        assert {row['action'] for row in actions} == {'face.enroll', 'face.delete'}
