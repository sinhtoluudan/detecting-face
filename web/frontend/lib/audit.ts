import { requestLabels, roles, Row, statusLabels, vnDate } from './api';

type AuditContext = { users: Row[]; departments: Row[]; shifts: Row[] };

const actionLabels: Record<string, string> = {
  'account.password': 'Đổi mật khẩu',
  'user.create': 'Thêm nhân viên',
  'user.update': 'Cập nhật nhân viên',
  'user.delete': 'Xóa nhân viên',
  'department.create': 'Thêm phòng ban',
  'department.update': 'Cập nhật phòng ban',
  'department.delete': 'Xóa phòng ban',
  'shift.create': 'Thêm ca làm việc',
  'shift.update': 'Cập nhật ca làm việc',
  'shift.delete': 'Xóa ca làm việc',
  'assignment.create': 'Phân ca cho nhân viên',
  'assignment.delete': 'Hủy phân ca',
  'holiday.set': 'Thiết lập ngày nghỉ lễ',
  'holiday.delete': 'Xóa ngày nghỉ lễ',
  'request.create': 'Tạo đơn đề nghị',
  'request.cancel': 'Hủy đơn đề nghị',
  'request.approved': 'Duyệt đơn đề nghị',
  'request.rejected': 'Từ chối đơn đề nghị',
  'attendance.in': 'Ghi giờ vào ca',
  'attendance.out': 'Ghi giờ tan ca',
  'attendance.correct': 'Điều chỉnh chấm công',
  'face.enroll': 'Đăng ký mẫu khuôn mặt',
  'face.delete': 'Xóa mẫu khuôn mặt',
  'face.import': 'Nhập mẫu khuôn mặt',
  'month.close': 'Chốt bảng công tháng',
  'month.reopen': 'Mở lại bảng công tháng',
  'demo.attendance': 'Sửa giờ chấm công mẫu',
  'demo.seed': 'Bổ sung dữ liệu mẫu',
};

const fieldLabels: Record<string, string> = {
  code: 'Mã nhân viên',
  name: 'Tên',
  username: 'Tên đăng nhập',
  role: 'Vai trò',
  department_id: 'Phòng ban',
  title: 'Chức danh',
  phone: 'Số điện thoại',
  default_shift_id: 'Ca làm mặc định',
  default_shift_from: 'Ngày áp dụng ca mặc định',
  joined_date: 'Ngày vào làm',
  active: 'Trạng thái',
  password_changed: 'Mật khẩu đăng nhập',
  deleted_at: 'Thời điểm xóa',
  description: 'Mô tả',
  manager_id: 'Quản lý phòng ban',
  start: 'Bắt đầu',
  end: 'Kết thúc',
  break_start: 'Bắt đầu nghỉ giữa ca',
  break_end: 'Kết thúc nghỉ giữa ca',
  grace_minutes: 'Số phút cho phép đi trễ',
  color: 'Màu ca',
  weekdays: 'Ngày trong tuần',
  user_id: 'Nhân viên',
  user_ids: 'Nhân viên được phân ca',
  shift_id: 'Ca làm',
  shift_name: 'Ca làm',
  start_date: 'Ngày bắt đầu',
  end_date: 'Ngày kết thúc',
  date: 'Ngày',
  holiday: 'Ngày nghỉ lễ',
  assignments_updated: 'Số lượt phân ca cập nhật',
  type: 'Loại đơn',
  reason: 'Lý do',
  paid: 'Nghỉ hưởng lương',
  leave_hours: 'Số giờ nghỉ',
  check_in: 'Giờ vào ca',
  check_out: 'Giờ tan ca',
  status: 'Trạng thái đơn',
  reviewer_name: 'Người duyệt',
  review_note: 'Phản hồi',
  reviewed_at: 'Thời điểm duyệt',
  source: 'Nguồn chấm công',
  out_source: 'Nguồn chấm tan ca',
  kiosk_status: 'Trạng thái lúc vào',
  locked: 'Trạng thái bảng công',
  rows: 'Số dòng bảng công',
  samples: 'Số mẫu khuôn mặt',
  count: 'Số lượt phân ca',
  collections: 'Nhóm dữ liệu được bổ sung',
  shift: 'Ca làm',
};

const collectionLabels: Record<string, string> = {
  assignments: 'Phân ca',
  attendance: 'Chấm công',
  audit: 'Lịch sử thao tác',
  departments: 'Phòng ban',
  face_attempts: 'Lượt nhận diện đang xử lý',
  face_profiles: 'Hồ sơ khuôn mặt',
  holidays: 'Ngày nghỉ lễ',
  months: 'Bảng công tháng',
  rate_limits: 'Giới hạn thao tác',
  requests: 'Đơn đề nghị',
  sessions: 'Phiên đăng nhập',
  shifts: 'Ca làm',
  users: 'Nhân viên',
};

const sources: Record<string, string> = {
  face: 'Camera',
  manual: 'Nhập tay',
  correction: 'Đơn bổ sung công',
  demo: 'Dữ liệu mẫu',
};
const weekdays = ['Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy', 'Chủ nhật'];
const metadata = new Set([
  'id',
  '_id',
  'created_at',
  'updated_at',
  'assignment_id',
  'request_id',
  'reviewer_id',
  'single_scan',
]);
const localClock = new Intl.DateTimeFormat('vi-VN', {
  timeZone: 'Asia/Ho_Chi_Minh',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
});

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function fields(snapshot: unknown, parent = ''): [string, unknown][] {
  if (!isRecord(snapshot)) return [];
  return Object.entries(snapshot).flatMap<[string, unknown]>(([key, value]) => {
    if (metadata.has(key)) return [];
    const path = parent ? parent + '.' + key : key;
    return isRecord(value) ? fields(value, path) : [[path, value]];
  });
}

function fieldLabel(field: string, action: string): string {
  if (field === 'name') {
    if (action.startsWith('user.')) return 'Họ và tên';
    if (action.startsWith('department.')) return 'Tên phòng ban';
    if (action.startsWith('shift.')) return 'Tên ca làm';
    if (action.startsWith('holiday.')) return 'Tên ngày nghỉ';
  }
  return field
    .split('.')
    .map((part) => fieldLabels[part] ?? part.replaceAll('_', ' '))
    .join(' · ');
}

function employeeName(id: unknown, { users }: AuditContext): string {
  const person = users.find((user) => user.id === id);
  return person ? [person.name, person.code].filter(Boolean).join(' · ') : String(id ?? '');
}

function formatValue(value: unknown, field: string, action: string, context: AuditContext): string {
  if (value == null || value === '') return '—';
  const key = field.split('.').at(-1) ?? field;
  if (Array.isArray(value)) {
    if (!value.length) return '—';
    if (key === 'weekdays') return value.map((day) => weekdays[day] ?? String(day)).join(', ');
    if (key === 'user_ids') return value.map((id) => employeeName(id, context)).join(', ');
    if (key === 'collections')
      return value.map((name) => collectionLabels[name] ?? String(name)).join(', ');
    return value.map((item) => formatValue(item, key, action, context)).join(', ');
  }
  if (typeof value === 'boolean') {
    if (key === 'locked') return value ? 'Đã chốt' : 'Đang mở';
    if (key === 'active')
      return action.startsWith('shift.')
        ? value
          ? 'Đang sử dụng'
          : 'Ngưng sử dụng'
        : value
          ? 'Hoạt động'
          : 'Đã khóa';
    if (key === 'password_changed') return value ? 'Đã cập nhật' : '—';
    return value ? 'Có' : 'Không';
  }
  if (typeof value === 'number') return new Intl.NumberFormat('vi-VN').format(value);
  if (typeof value !== 'string') return '—';
  if (key === 'role') return roles[value] ?? value;
  if (key === 'type') return requestLabels[value] ?? value;
  if (key === 'status' || key === 'kiosk_status') return statusLabels[value] ?? value;
  if (key === 'source' || key === 'out_source') return sources[value] ?? value;
  if (key === 'department_id')
    return context.departments.find((row) => row.id === value)?.name ?? value;
  if (key === 'shift_id' || key === 'default_shift_id')
    return context.shifts.find((row) => row.id === value)?.name ?? value;
  if (key === 'user_id' || key === 'manager_id') return employeeName(value, context);
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) {
    const stamp = new Date(value);
    if (!Number.isNaN(stamp.getTime())) {
      const ms = stamp.getMilliseconds();
      const clock = localClock.format(stamp) + (ms ? ',' + String(ms).padStart(3, '0') : '');
      return `${clock} · ${vnDate(value)}`;
    }
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return vnDate(value);
  if (/^\d{2}:\d{2}:00$/.test(value)) return value.slice(0, 5);
  return value;
}

function subjectLabel(row: Row, context: AuditContext): string {
  const { action, target } = row;
  const snapshot = { ...row.before, ...row.after, ...row.subject };
  if (action.startsWith('user.') && snapshot.name) {
    return [snapshot.name, snapshot.code].filter(Boolean).join(' · ');
  }
  if (action.startsWith('month.') && typeof target === 'string')
    return `Tháng ${target.slice(5)}/${target.slice(0, 4)}`;
  if (action.startsWith('face.') || action === 'account.password')
    return employeeName(target, context);
  if (snapshot.user_id) {
    return [employeeName(snapshot.user_id, context), snapshot.date && vnDate(snapshot.date)]
      .filter(Boolean)
      .join(' · ');
  }
  return (
    snapshot.name ?? snapshot.shift_name ?? (action.startsWith('holiday.') ? vnDate(target) : '')
  );
}

export function presentAudit(row: Row, context: AuditContext) {
  const { action } = row;
  const before = new Map(fields(row.before));
  // Older cancellation records captured the request before the update only.
  const after = new Map(
    fields(
      row.after ??
        (action === 'request.cancel' && before.has('status') ? { status: 'cancelled' } : null)
    )
  );
  // Some actions persist only the fields written in the after snapshot.
  const keys = after.size ? [...after.keys()] : [...before.keys()];
  const changes = keys.flatMap((key) => {
    const previous = formatValue(before.get(key), key, action, context);
    const next = formatValue(after.get(key), key, action, context);
    return previous === next
      ? []
      : [{ key, label: fieldLabel(key, action), before: previous, after: next }];
  });
  return {
    actionLabel: actionLabels[action] ?? action,
    subject: subjectLabel(row, context),
    changes,
    emptyDetail:
      action === 'account.password'
        ? 'Đã cập nhật mật khẩu đăng nhập.'
        : keys.length
          ? 'Các giá trị đã lưu giống nhau.'
          : 'Bản ghi này chỉ lưu thông tin thao tác.',
  };
}
