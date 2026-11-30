from datetime import timedelta
from secrets import compare_digest
from fastapi import APIRouter, Depends, Header, HTTPException
from . import database as store, config
from .schemas import FaceEnroll, KioskFaceFrame, FacePunch, ReasonInput
from .security import current_user, roles, audit, throttle
from .services import get, serialized, kiosk_slot, check_open
from .face_service import extract, normalize, match, gallery
from .calculations import CHECKOUT_WINDOW, bounds, parse_dt

router = APIRouter(prefix='/faces', tags=['Khuôn mặt — kế thừa nhánh khang'])
face_management = roles('admin', 'hr')
KIOSK_LABELS = {'on_time': 'Đúng giờ', 'late': 'Đi trễ', 'outside_shift': 'Ngoài ca'}


def local_stamp(stamp):
    return parse_dt(stamp).astimezone(config.TZ) if stamp else None


def kiosk_result(person, record, action):
    status = record['kiosk_status']
    label = KIOSK_LABELS[status]
    return {
        'confirmed': True,
        'count': 3,
        'action': action,
        'status': status,
        'message': f"{person['name']} · Chấm công thành công · {label}",
        'employee': {'name': person['name'], 'code': person.get('code', '')},
        'check_in': local_stamp(record.get('check_in')),
        'check_out': local_stamp(record.get('check_out')),
        'shift_name': record['shift']['name'],
        'status_label': label,
    }


def kiosk_checkout_record(person, current, key):
    # Include completed records so repeated scans cannot close an older shift.
    record = store.db.attendance.find_one(
        {
            'user_id': person['_id'],
            'source': 'face',
            'kiosk_status': {'$exists': True},
            'check_in': {'$ne': None},
        },
        sort=[('check_in', -1)],
    )
    if not record:
        store.db.face_attempts.delete_one({'_id': key})
        raise HTTPException(409, 'Chưa có lượt vào trên FaceCam để ghi lượt ra')
    if record.get('check_out'):
        store.db.face_attempts.delete_one({'_id': key})
        stamp = local_stamp(record['check_out']).strftime('%H:%M:%S · %d/%m/%Y')
        raise HTTPException(409, f"{person['name']} · Đã tan ca lúc {stamp}")
    message = ''
    if current <= parse_dt(record['check_in']):
        message = 'Chưa thể chấm tan ca ngay sau lượt vào'
    elif record['shift_id']:
        _, end, _ = bounds(record['date'], record['shift'])
        deadline = end + CHECKOUT_WINDOW
        if current < end:
            message = f'Chưa đến giờ chấm tan ca ({end:%H:%M})'
        elif current >= deadline:
            message = f'Đã đóng giờ chấm tan ca lúc {deadline:%H:%M · %d/%m/%Y}'
    elif current.astimezone(config.TZ).date().isoformat() != record['date']:
        message = 'Đã hết ngày chấm công ngoài ca'
    if message:
        store.db.face_attempts.delete_one({'_id': key})
        raise HTTPException(409, message)
    check_open(record['date'])
    return record


@router.get('/profiles')
def profiles(user=Depends(face_management)):
    profiles = {
        profile['_id']: profile
        for profile in store.db.face_profiles.aggregate(
            [
                {
                    '$project': {
                        'samples': {'$size': {'$ifNull': ['$vectors', []]}},
                        'updated_at': 1,
                    }
                }
            ]
        )
    }
    return {
        'enabled': config.FACE_ENABLED,
        'threshold': config.FACE_THRESHOLD,
        'minimum_samples': 5,
        'items': [
            {
                'user_id': x['_id'],
                'name': x['name'],
                'code': x['code'],
                'samples': profiles.get(x['_id'], {}).get('samples', 0),
                'updated_at': profiles.get(x['_id'], {}).get('updated_at'),
            }
            for x in store.db.users.find({'active': True}, {'name': 1, 'code': 1})
        ],
    }


@router.post('/{user_id}/enroll')
@serialized
def enroll(user_id: str, data: FaceEnroll, user=Depends(face_management)):
    target = get('users', user_id)
    if not target['active']:
        raise HTTPException(409, 'Nhân viên đã ngừng hoạt động')
    if not data.consent:
        raise HTTPException(422, 'Cần sự đồng ý của nhân viên trước khi lưu mẫu')
    throttle('enroll:' + user['_id'], 120, 60)
    vector, regions, _ = extract(data.image)
    profile = store.db.face_profiles.find_one({'_id': user_id}) or {'vectors': []}
    if len(profile['vectors']) >= 60:
        raise HTTPException(409, 'Đã đủ 60 mẫu. Xóa và đăng ký lại nếu cần')
    if any(float(normalize(v) @ vector) > 0.9995 for v in profile['vectors']):
        raise HTTPException(409, 'Mẫu gần như trùng. Hãy đổi góc nhẹ rồi thử lại')
    # Keep same buffalo_l 512-D embeddings and region descriptors as desktop.
    store.db.face_profiles.update_one(
        {'_id': user_id},
        {
            '$push': {
                'vectors': vector.tolist(),
                'regions': {k: v.tolist() for k, v in regions.items()},
            },
            '$set': {
                'model': 'buffalo_l',
                'updated_at': store.now(),
                'consent_at': store.now(),
                'enrolled_by': user['_id'],
            },
        },
        upsert=True,
    )
    audit(
        user,
        'face.enroll',
        user_id,
        before={'samples': len(profile['vectors'])},
        after={'samples': len(profile['vectors']) + 1},
    )
    return {'samples': len(profile['vectors']) + 1, 'message': 'Đã lưu mẫu khuôn mặt'}


@router.post('/{user_id}/delete')
@serialized
def delete_face(user_id: str, data: ReasonInput, user=Depends(face_management)):
    get('users', user_id)
    profile = store.db.face_profiles.find_one_and_delete(
        {'_id': user_id}, projection={'vectors': 1}
    )
    store.db.face_attempts.delete_many({'user_id': user_id})
    audit(
        user,
        'face.delete',
        user_id,
        before={'samples': len((profile or {}).get('vectors', []))},
        after={'samples': 0},
        reason=data.reason,
    )
    return {'message': 'Đã xóa mẫu khuôn mặt đang lưu'}


@router.post('/kiosk/punch')
@serialized
def kiosk_punch(data: KioskFaceFrame, kiosk_key: str = Header(default='', alias='X-FaceCam-Kiosk')):
    secret = config.FACECAM_KIOSK_KEY
    if not secret or not compare_digest(kiosk_key.encode(), secret.encode()):
        raise HTTPException(403, 'Máy này chưa được cấp quyền chấm công')
    throttle('face:kiosk', 60, 60)
    key = 'kiosk'
    try:
        vector, _, frame_hash = extract(data.image)
    except HTTPException:
        store.db.face_attempts.delete_one({'_id': key})
        raise

    candidate, _, _ = match(
        vector, gallery(), threshold=config.FACE_THRESHOLD, margin=config.FACE_MARGIN, min_samples=5
    )
    person = store.db.users.find_one({'_id': candidate, 'active': True}) if candidate else None
    if not person:
        store.db.face_attempts.delete_one({'_id': key})
        raise HTTPException(422, 'Chưa nhận ra nhân viên đã đăng ký')

    current = store.now()
    state = store.db.face_attempts.find_one({'_id': key})
    if (
        not state
        or state['expires_at'] <= current
        or state['user_id'] != candidate
        or state.get('action', 'in') != data.action
        or state.get('attempt_id') != data.attempt_id
        or 'first_seen' not in state
    ):
        state = {
            '_id': key,
            'user_id': candidate,
            'action': data.action,
            'attempt_id': data.attempt_id,
            'first_seen': current,
            'hashes': [],
        }
    seen = state['first_seen']
    if data.action == 'out':
        existing = kiosk_checkout_record(person, current, key)
    else:
        day, shift, status = kiosk_slot(seen, person)
        check_open(day)
        shift_id = shift['id'] if shift else None
        slot_id = f"kiosk:{candidate}:{day}:{shift_id or 'outside'}"
        scheduled = (
            store.db.assignments.find_one({'user_id': candidate, 'date': day, 'shift_id': shift_id})
            if shift
            else None
        )
        assignment_id = scheduled['_id'] if scheduled else slot_id
        existing = store.db.attendance.find_one(
            {'assignment_id': {'$in': [assignment_id, slot_id]}}
        )
        if existing:
            store.db.face_attempts.delete_one({'_id': key})
            stamp = local_stamp(existing.get('check_in') or existing.get('check_out'))
            time_label = stamp.strftime('%H:%M:%S') if stamp else ''
            display = KIOSK_LABELS.get(
                existing.get('kiosk_status'), (shift or {}).get('name', 'Ngoài ca')
            )
            raise HTTPException(409, f"{person['name']} · Đã chấm công {time_label} · {display}")
    if frame_hash not in state['hashes']:
        state['hashes'].append(frame_hash)
    count = len(state['hashes'])
    if count < 3:
        state['expires_at'] = seen + timedelta(seconds=15)
        store.db.face_attempts.replace_one({'_id': key}, state, upsert=True)
        return {
            'confirmed': False,
            'count': count,
            'message': f"Đang xác nhận {person['name']} · {count}/3",
        }

    if data.action == 'out':
        updated = {'check_out': seen, 'out_source': 'face'}
        result = store.db.attendance.update_one(
            {'_id': existing['_id'], 'check_out': None}, {'$set': updated}
        )
        if not result.modified_count:
            store.db.face_attempts.delete_one({'_id': key})
            raise HTTPException(409, 'Ca này đã có lượt ra')
        record = {**existing, **updated}
        audit(
            person,
            'attendance.out',
            record['assignment_id'],
            store.public(existing),
            store.public(record),
        )
    else:
        holiday = store.db.holidays.find_one({'_id': day}) or {}
        shift_snapshot = shift or {'id': None, 'name': 'Ngoài ca', 'start': '', 'end': ''}
        record = {
            '_id': store.uid(),
            'assignment_id': assignment_id,
            'user_id': candidate,
            'date': day,
            'shift_id': shift_id,
            'shift': shift_snapshot,
            'holiday': holiday.get('name', ''),
            'check_in': seen,
            'check_out': None,
            'single_scan': True,
            'source': 'face',
            'kiosk_status': status,
        }
        store.db.attendance.insert_one(record)
        audit(person, 'attendance.in', assignment_id, after=store.public(record))
    store.db.face_attempts.delete_one({'_id': key})
    return kiosk_result(person, record, data.action)


@router.post('/punch')
def face_punch(data: FacePunch, user=Depends(current_user)):
    raise HTTPException(403, 'Vui lòng chấm công tại máy FaceCam chung')
