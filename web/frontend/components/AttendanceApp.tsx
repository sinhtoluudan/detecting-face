'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import Link from 'next/link';
import {
  LayoutDashboard,
  Clock3,
  Users,
  Building2,
  CalendarClock,
  CalendarDays,
  ClipboardList,
  ScanFace,
  ShieldCheck,
  LogOut,
  ChevronRight,
  Plus,
  ArrowRight,
  Check,
  CheckCircle2,
  X,
  Pencil,
  Trash2,
  Menu,
  RefreshCw,
  Sun,
  KeyRound,
  Camera,
  AlertCircle,
  Timer,
} from 'lucide-react';
import {
  api,
  write,
  setCsrf,
  Row,
  roles,
  requestLabels,
  vnDate,
  vnTime,
  todayVN,
  hours,
  initials,
} from '@/lib/api';
import { presentAudit } from '@/lib/audit';
import { Badge, Empty, Loading, Modal, Editor, Field, SearchBox, Table } from './UI';
import FaceCamera from './Camera';

const navigation = [
  { path: 'dashboard', label: 'Tổng quan', icon: LayoutDashboard },
  {
    path: 'daily-attendance',
    label: 'Đi làm theo ngày',
    icon: CalendarDays,
    roles: ['admin', 'hr', 'manager'],
  },
  { path: 'employees', label: 'Nhân viên', icon: Users, roles: ['admin', 'hr', 'manager'] },
  { path: 'departments', label: 'Phòng ban', icon: Building2, roles: ['admin', 'hr'] },
  { path: 'shifts', label: 'Ca làm việc', icon: CalendarClock },
  { path: 'requests', label: 'Đơn từ', icon: ClipboardList },
  { path: 'request-review', label: 'Duyệt đơn', icon: CheckCircle2, roles: ['admin', 'hr'] },
  { path: 'faces', label: 'Hồ sơ khuôn mặt', icon: ScanFace, roles: ['admin', 'hr'] },
  { path: 'audit', label: 'Lịch sử thao tác', icon: ShieldCheck, roles: ['admin', 'hr'] },
];
const descriptions: Record<string, string> = {
  'daily-attendance': 'Xem nhân viên đã chấm công theo ngày và phòng ban.',
  dashboard: 'Một góc nhìn rõ ràng cho ngày làm việc của bạn.',
  employees: 'Thông tin và tài khoản của đội ngũ, tại một nơi.',
  departments: 'Kết nối đội ngũ với đúng người quản lý.',
  shifts: 'Quản lý danh sách ca và gán ca cho từng người trong mục Nhân viên.',
  requests: 'Gửi đề nghị và theo dõi các đơn của bạn.',
  'request-review': 'Xem và xử lý đơn do các tài khoản khác gửi.',
  faces: 'Đăng ký mẫu và quản lý nhận diện từ FaceCam.',
  audit: 'Theo dõi ai đã thay đổi dữ liệu và lý do.',
};
const blankOption = { value: '', label: 'Chưa chọn' };
const minPasswordLength = 8;
function Person({ name, code }: { name: string; code?: string }) {
  return (
    <div className="person">
      <span className="avatar">{initials(name)}</span>
      <div>
        <strong>{name}</strong>
        {code && <small>{code}</small>}
      </div>
    </div>
  );
}
function Metric({
  label,
  value,
  foot,
  icon: Icon,
  tone = 'mint',
}: {
  label: string;
  value: React.ReactNode;
  foot: string;
  icon: any;
  tone?: string;
}) {
  return (
    <article className="metric">
      <div className="metric-top">
        <span>{label}</span>
        <span className={'metric-icon ' + tone}>
          <Icon size={19} />
        </span>
      </div>
      <strong className="metric-number">{value}</strong>
      <small>{foot}</small>
    </article>
  );
}

type PersonalAttendance = {
  date: string;
  days: { date: string; check_ins: number; check_outs: number }[];
  today: {
    status: string;
    shift_name: string | null;
    check_in: string | null;
    check_out: string | null;
  };
};

function ManagerAttendance({ attendance }: { attendance: PersonalAttendance }) {
  const { date, days, today } = attendance;
  const todayLabel = vnDate(date);
  const maxCount = Math.max(1, ...days.flatMap((day) => [day.check_ins, day.check_outs]));
  const timeLabel = (stamp: string | null, empty: string) => {
    if (!stamp) return empty;
    const stampDate = vnDate(stamp);
    return stampDate === todayLabel ? vnTime(stamp) : `${vnTime(stamp)} · ${stampDate}`;
  };

  return (
    <section className="dashboard-personal" aria-labelledby="my-attendance-title">
      <h2 id="my-attendance-title">Chấm công của tôi</h2>
      <div className="dashboard-grid">
        <article className="card personal-punch-today">
          <div className="card-head">
            <div>
              <h3>Chấm công hôm nay</h3>
              <p>{todayLabel}</p>
            </div>
            <Badge status={today.status} />
          </div>
          <dl>
            <div className="summary-line">
              <dt>Ca làm</dt>
              <dd>{today.shift_name || '—'}</dd>
            </div>
            <div className="summary-line">
              <dt>Giờ vào</dt>
              <dd>{timeLabel(today.check_in, 'Chưa chấm vào')}</dd>
            </div>
            <div className="summary-line">
              <dt>Giờ ra</dt>
              <dd>{timeLabel(today.check_out, 'Chưa chấm ra')}</dd>
            </div>
          </dl>
        </article>
        <article className="card">
          <div className="card-head">
            <div>
              <h3>Lượt chấm công cá nhân</h3>
              <p>7 ngày gần nhất</p>
            </div>
            <div className="personal-punch-legend">
              <span>
                <i />
                Vào ca
              </span>
              <span>
                <i />
                Tan ca
              </span>
            </div>
          </div>
          <div className="personal-punch-chart">
            {days.map((day) => {
              const label = `${vnDate(day.date)}, ${day.check_ins} lượt vào ca, ${day.check_outs} lượt tan ca`;
              return (
                <div
                  className="personal-punch-day"
                  key={day.date}
                  role="img"
                  aria-label={label}
                  title={label}
                >
                  <span aria-hidden="true">
                    {day.check_ins} / {day.check_outs}
                  </span>
                  <div className="personal-punch-bars" aria-hidden="true">
                    <div style={{ height: `${(100 * day.check_ins) / maxCount}%` }} />
                    <div style={{ height: `${(100 * day.check_outs) / maxCount}%` }} />
                  </div>
                  <time dateTime={day.date} aria-hidden="true">
                    {day.date.slice(8)}/{day.date.slice(5, 7)}
                  </time>
                </div>
              );
            })}
          </div>
        </article>
      </div>
    </section>
  );
}

function TodayAttendanceTable({ rows }: { rows: Row[] }) {
  return (
    <Table
      rows={rows}
      columns={[
        {
          title: 'Nhân viên',
          render: (r) => <Person name={r.employee_name} code={r.employee_code} />,
        },
        {
          title: 'Ca làm',
          render: (r) => (
            <>
              <strong>{r.shift.name}</strong>
              <small className="block muted">
                {r.shift.start && `${r.shift.start.slice(0, 5)} — ${r.shift.end.slice(0, 5)}`}
              </small>
            </>
          ),
        },
        {
          title: 'Giờ vào',
          render: (r) => (
            <span className={r.late_minutes ? 'text-amber' : 'tabular'}>{vnTime(r.check_in)}</span>
          ),
        },
        { title: 'Giờ ra', render: (r) => vnTime(r.check_out) },
        {
          title: 'Trạng thái',
          render: (r) => <Badge status={r.check_out ? 'checked_out' : r.status} />,
        },
      ]}
    />
  );
}

type PageData = {
  value: any;
  users?: Row[];
  depts?: Row[];
  shifts?: Row[];
  holidays?: Row[];
};

async function loadPage(
  page: string,
  role: string,
  month: string,
  attendanceMonth: string,
  managesStaff: boolean
): Promise<PageData> {
  const departmentsPath = managesStaff ? '/departments' : '/departments/labels';

  switch (page) {
    case 'dashboard':
      return {
        value: await api(role === 'manager' ? '/attendance/personal' : '/dashboard?month=' + month),
      };
    case 'daily-attendance': {
      const [value, users, depts] = await Promise.all([
        api('/reports?month=' + attendanceMonth),
        api('/users'),
        api(departmentsPath),
      ]);
      return { value, users, depts };
    }
    case 'employees': {
      const [users, depts, shifts] = await Promise.all([
        api('/users?include_attendance=true'),
        api(departmentsPath),
        managesStaff ? api('/shifts') : [],
      ]);
      return { value: users, users, depts, shifts };
    }
    case 'departments': {
      const [users, depts] = await Promise.all([api('/users'), api('/departments')]);
      return { value: depts, users, depts };
    }
    case 'shifts': {
      const [shifts, holidays] = await Promise.all([api('/shifts'), api('/holidays')]);
      return { value: shifts, shifts, holidays };
    }
    case 'requests':
      return { value: await api('/requests?month=' + month) };
    case 'request-review':
      return { value: await api('/requests/review?month=' + month) };
    case 'faces':
      return { value: await api('/faces/profiles') };
    case 'audit': {
      const [value, users, depts, shifts] = await Promise.all([
        api('/audit'),
        api('/users'),
        api('/departments'),
        api('/shifts'),
      ]);
      return { value, users, depts, shifts };
    }
    default:
      return { value: null };
  }
}

export default function AttendanceApp() {
  const router = useRouter(),
    pathname = usePathname();
  const page = pathname.split('/')[1] || 'dashboard';
  const [user, setUser] = useState<Row | null>(null),
    [initial, setInitial] = useState(true),
    [loading, setLoading] = useState(false),
    [busy, setBusy] = useState(false);
  const [attendanceDate, setAttendanceDate] = useState(todayVN);
  const attendanceMonth = attendanceDate.slice(0, 7);
  const [month, setMonth] = useState(todayVN().slice(0, 7)),
    [loaded, setData] = useState<(PageData & { key: string }) | null>(null);
  const [modal, setModal] = useState<Row | null>(null),
    [toast, setToast] = useState<{ text: string; error?: boolean } | null>(null),
    [search, setSearch] = useState(''),
    [filter, setFilter] = useState('all'),
    [mobile, setMobile] = useState(false),
    [loadError, setLoadError] = useState('');
  const hr = !!user && ['admin', 'hr'].includes(user.role);
  const availablePages = user
    ? navigation.filter((item) => !item.roles || item.roles.includes(user.role))
    : [];
  const activePage = navigation.find((item) => item.path === page);
  const canOpen = availablePages.some((item) => item.path === page);
  const dataKey = `${user?.id || ''}/${page}/${month}/${attendanceMonth}`;
  const {
    value: data = null,
    users = [],
    depts = [],
    shifts = [],
    holidays = [],
  } = loaded?.key === dataKey ? loaded : {};
  const loadSequence = useRef(0);
  const notify = useCallback((text: string, error = false) => setToast({ text, error }), []);
  const closeModal = useCallback(() => setModal(null), []);
  useEffect(() => {
    api('/auth/me')
      .then((r) => {
        setUser(r.user);
        setCsrf(r.csrf);
      })
      .catch(() => {})
      .finally(() => setInitial(false));
  }, []);
  useEffect(() => {
    if (toast) {
      const t = setTimeout(() => setToast(null), 7000);
      return () => clearTimeout(t);
    }
  }, [toast]);
  const load = useCallback(async () => {
    if (!user || !canOpen) return;
    const sequence = ++loadSequence.current;
    setLoading(true);
    setLoadError('');
    try {
      const result = await loadPage(page, user.role, month, attendanceMonth, hr);
      if (sequence === loadSequence.current) setData({ ...result, key: dataKey });
    } catch (e) {
      if (sequence !== loadSequence.current) return;
      const err = e as Error & { status: number };
      if (err.status === 401) {
        setUser(null);
        setCsrf('');
      } else setLoadError(err.message);
    } finally {
      if (sequence === loadSequence.current) setLoading(false);
    }
  }, [user, page, month, attendanceMonth, hr, canOpen, dataKey]);
  const latestLoad = useRef(load);
  useEffect(() => {
    latestLoad.current = load;
    setData(null);
    setSearch('');
    setFilter('all');
    setLoadError('');
    setLoading(false);
    load();
    return () => {
      loadSequence.current += 1;
    };
  }, [load]);
  useEffect(() => setModal(null), [page]);
  async function action(path: string, payload: any = {}, method = 'POST') {
    setBusy(true);
    try {
      const result = await write(path, payload, method);
      notify(result.message || 'Đã lưu thay đổi');
      setModal(null);
      await latestLoad.current();
      return true;
    } catch (e) {
      notify(
        (e as Error).name === 'TimeoutError'
          ? 'Máy chủ phản hồi quá lâu. Kiểm tra FastAPI và thử lại.'
          : (e as Error).message,
        true
      );
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function logout() {
    try {
      await write('/auth/logout', {});
      setUser(null);
      setCsrf('');
      setData(null);
      router.push('/');
    } catch (e) {
      notify(
        (e as Error).name === 'TimeoutError'
          ? 'Máy chủ phản hồi quá lâu. Kiểm tra FastAPI và thử lại.'
          : (e as Error).message,
        true
      );
    }
  }
  const department = (id: string) => depts.find((d) => d.id === id)?.name || 'Chưa phân phòng';
  const searchTerm = search.toLocaleLowerCase('vi');
  const matchSearch = (row: Row) =>
    !searchTerm || JSON.stringify(row).toLocaleLowerCase('vi').includes(searchTerm);
  const activeTitle = activePage?.label || 'Không tìm thấy trang';
  if (initial)
    return (
      <div className="splash">
        <span className="brand-mark">
          <ScanFace />
        </span>
        <Loading />
      </div>
    );
  if (!user)
    return (
      <div className="login-page">
        <div className="login-story">
          <div className="brand">
            <span className="brand-mark">
              <ScanFace />
            </span>
            <span>
              FaceCam<small>WORKSPACE</small>
            </span>
          </div>
          <div>
            <span className="eyebrow">MỖI NGÀY LÀM VIỆC ĐỀU CÓ Ý NGHĨA</span>
            <h1>
              Đúng giờ.
              <br />
              Đúng người.
              <br />
              <em>Cùng tiến xa.</em>
            </h1>
            <p>Một không gian cho chấm công, lịch làm việc và đội ngũ của bạn.</p>
          </div>
          <div className="login-visual">
            <div className="visual-orbit" />
            <div className="visual-card">
              <CheckCircle2 size={28} />
              <span>
                Một khởi đầu tốt<strong>Sẵn sàng cho ngày mới</strong>
              </span>
            </div>
            <div className="visual-mini">
              <Clock3 size={18} /> Mỗi giờ làm đều được ghi nhận
            </div>
          </div>
          <p className="login-bottom">FACECAM &nbsp; / &nbsp; PEOPLE FIRST, ALWAYS.</p>
        </div>
        <div className="login-main">
          <div className="login-form">
            <span className="eyebrow teal">CHÀO MỪNG TRỞ LẠI</span>
            <h2>
              Đăng nhập không gian
              <br />
              làm việc của bạn.
            </h2>
            <p className="muted">Sử dụng tài khoản được quản trị viên cấp.</p>
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                setBusy(true);
                const f = new FormData(e.currentTarget);
                try {
                  const r = await write('/auth/login', {
                    username: f.get('username'),
                    password: f.get('password'),
                  });
                  setUser(r.user);
                  setCsrf(r.csrf);
                  router.push('/dashboard');
                } catch (e) {
                  notify(
                    (e as Error).name === 'TimeoutError'
                      ? 'Máy chủ phản hồi quá lâu. Kiểm tra FastAPI và thử lại.'
                      : (e as Error).message,
                    true
                  );
                } finally {
                  setBusy(false);
                }
              }}
            >
              <label>
                <span>Tên đăng nhập</span>
                <input
                  name="username"
                  placeholder="Tên đăng nhập của bạn"
                  required
                  autoComplete="username"
                />
              </label>
              <label>
                <span>Mật khẩu</span>
                <input
                  name="password"
                  type="password"
                  placeholder="Nhập mật khẩu"
                  required
                  autoComplete="current-password"
                />
              </label>
              <button className="btn primary login-button" disabled={busy}>
                {busy ? 'Đang đăng nhập…' : 'Đăng nhập'}
                <ArrowRight size={18} />
              </button>
            </form>
            <div className="notice">
              <ShieldCheck size={19} />
              <span>Phiên đăng nhập bảo mật. Quyền truy cập được kiểm tra theo vai trò.</span>
            </div>
            <p className="small muted">Cần tài khoản hoặc quên mật khẩu? Liên hệ quản trị viên.</p>
          </div>
          <small className="login-footer">FaceCam Attendance · Next.js + FastAPI + MongoDB</small>
        </div>
        {toast && (
          <div className={'toast ' + (toast.error ? 'error' : '')} role="alert">
            {toast.text}
            <button onClick={() => setToast(null)} aria-label="Đóng thông báo">
              <X size={16} />
            </button>
          </div>
        )}
      </div>
    );

  function content() {
    if (!activePage)
      return <Empty text="Không tìm thấy trang" hint="Chọn một mục trong thanh điều hướng." />;
    if (!canOpen)
      return (
        <Empty
          text="Bạn không có quyền truy cập"
          hint="Chọn một mục khác trong thanh điều hướng."
        />
      );
    if (loading || !data) return <Loading />;
    if (page === 'daily-attendance') {
      const employeesById = new Map(users.map((employee) => [employee.id, employee]));
      const rows = (data.rows as Row[]).filter(
        (row) =>
          row.date === attendanceDate &&
          row.check_in &&
          (filter === 'all' || employeesById.get(row.user_id)?.department_id === filter)
      );
      return (
        <section className="card">
          <div className="card-head">
            <div>
              <h3>
                Đã chấm công <span className="count-pill">{rows.length}</span>
              </h3>
              <p>Ngày làm việc {vnDate(attendanceDate)}</p>
            </div>
            <div className="toolbar">
              <input
                aria-label="Ngày làm việc"
                type="date"
                value={attendanceDate}
                onChange={(e) => e.target.value && setAttendanceDate(e.target.value)}
              />
              <select
                aria-label="Phòng ban"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              >
                <option value="all">Tất cả phòng ban</option>
                {depts.map((dept) => (
                  <option key={dept.id} value={dept.id}>
                    {dept.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {rows.length ? (
            <Table
              rows={rows}
              columns={[
                {
                  title: 'Nhân viên',
                  render: (r) => <Person name={r.employee_name} code={r.employee_code} />,
                },
                {
                  title: 'Phòng ban',
                  render: (r) => department(employeesById.get(r.user_id)?.department_id),
                },
                { title: 'Ca làm', render: (r) => r.shift.name },
                { title: 'Giờ chấm công', render: (r) => vnTime(r.check_in) },
                {
                  title: 'Trạng thái',
                  render: (r) => <Badge status={r.check_out ? 'checked_out' : r.status} />,
                },
              ]}
            />
          ) : (
            <Empty text="Chưa có lượt chấm công" hint="Chọn ngày hoặc phòng ban khác để xem." />
          )}
        </section>
      );
    }
    if (page === 'dashboard') {
      const welcome = (
        <section className="welcome-banner">
          <div>
            <span className="eyebrow">CÙNG NHAU LÀM VIỆC TỐT HƠN</span>
            <h2>
              Chào {user!.name.split(' ').at(-1)}, một ngày tốt lành <Sun size={26} />
            </h2>
            <p>
              {data.pending_requests
                ? `Bạn có ${data.pending_requests} đơn đang chờ xử lý.`
                : 'Mọi thứ đã sẵn sàng cho ngày làm việc hôm nay.'}
            </p>
          </div>
          <div className="banner-art" aria-hidden="true">
            <div className="clock-art">
              <span />
              <i />
              <b />
            </div>
            <div className="floating-check">
              <Check size={22} />
            </div>
          </div>
        </section>
      );
      if (user?.role === 'manager')
        return (
          <>
            {welcome}
            <ManagerAttendance attendance={data} />
          </>
        );
      const attendanceByDate = new Map<string, { count: number; total: number }>();
      for (const row of data.rows as Row[]) {
        const day = attendanceByDate.get(row.date) || { count: 0, total: 0 };
        day.total += 1;
        if (row.check_in) day.count += 1;
        attendanceByDate.set(row.date, day);
      }
      const today = new Date(todayVN() + 'T12:00:00+07:00');
      const week = Array.from({ length: 7 }, (_, i) => {
        const d = new Date(today);
        d.setDate(d.getDate() - 6 + i);
        const day = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh' }).format(d);
        return {
          label: d.toLocaleDateString('vi-VN', { weekday: 'short', timeZone: 'Asia/Ho_Chi_Minh' }),
          ...(attendanceByDate.get(day) || { count: 0, total: 0 }),
        };
      });
      return (
        <>
          {welcome}
          <section className="metrics">
            <Metric
              label="Nhân viên đang hoạt động"
              value={data.active_employees}
              foot="Trong phạm vi quản lý của bạn"
              icon={Users}
            />
            <Metric
              label="Đã chấm công hôm nay"
              value={
                <>
                  {data.checked_today}
                  <em> / {data.scheduled_today}</em>
                </>
              }
              foot="Theo ca đã phân hôm nay"
              icon={CheckCircle2}
              tone="blue"
            />
            <Metric
              label="Đi trễ hôm nay"
              value={data.late_today}
              foot="Đã áp dụng thời gian cho phép"
              icon={Timer}
              tone="amber"
            />
            <Metric
              label="Đơn đang chờ duyệt"
              value={data.pending_requests}
              foot="Đơn do bạn gửi"
              icon={ClipboardList}
              tone="purple"
            />
          </section>
          <section className="dashboard-grid">
            <div className="card">
              <div className="card-head">
                <div>
                  <h3>Nhịp làm việc trong tuần</h3>
                  <p>Lượt vào ca trong 7 ngày gần nhất · dữ liệu tháng đang chọn</p>
                </div>
                <span className="chart-legend">
                  <i />
                  Đã vào ca
                </span>
              </div>
              <div className="bar-chart">
                {week.map((d, i) => (
                  <div className="bar-column" key={i}>
                    <span>{d.count}</span>
                    <div className="bar-track">
                      <div style={{ height: `${d.total ? (d.count / d.total) * 100 : 0}%` }} />
                    </div>
                    <small>{d.label}</small>
                  </div>
                ))}
              </div>
            </div>
            <div className="card summary-card">
              <span className="eyebrow teal">
                THÁNG {month.slice(5)}/{month.slice(0, 4)}
              </span>
              <h3>Từng giờ đều được ghi nhận.</h3>
              <div className="summary-number">
                {hours(data.totals.worked_minutes)}
                <span>giờ làm thực tế</span>
              </div>
              <div className="summary-line">
                <span>Nghỉ hưởng lương</span>
                <strong>{hours(data.totals.paid_leave_minutes)} giờ</strong>
              </div>
              <div className="summary-line">
                <span>Tăng ca được duyệt</span>
                <strong>{hours(data.totals.overtime_minutes)} giờ</strong>
              </div>
            </div>
          </section>
          <section className="card">
            <div className="card-head">
              <div>
                <h3>
                  Đội ngũ hôm nay <span className="count-pill">{data.today_rows.length}</span>
                </h3>
                <p>Tổng hợp theo ca làm và lượt chấm công</p>
              </div>
            </div>
            <TodayAttendanceTable rows={data.today_rows} />
          </section>
        </>
      );
    }
    if (page === 'employees')
      return (
        <div className="card">
          <div className="card-head">
            <div>
              <h3>
                Danh sách nhân viên <span className="count-pill">{users.length}</span>
              </h3>
              <p>Khóa tài khoản vẫn giữ nguyên lịch sử công</p>
            </div>
            <SearchBox value={search} onChange={setSearch} />
          </div>
          <Table
            rows={users.filter(matchSearch)}
            columns={[
              { title: 'Nhân viên', render: (r) => <Person name={r.name} code={r.code} /> },
              { title: 'Phòng ban', render: (r) => department(r.department_id) },
              {
                title: 'Tài khoản',
                render: (r) => (
                  <>
                    <strong>{r.username}</strong>
                    <small className="block muted">{roles[r.role]}</small>
                    <span className={'badge ' + (r.active ? 'present' : 'cancelled')}>
                      <i />
                      {r.active ? 'Hoạt động' : 'Đã khóa'}
                    </span>
                  </>
                ),
              },
              { title: 'Chức danh', render: (r) => r.title || '—' },
              {
                title: 'Chấm công hôm nay',
                render: (r) =>
                  r.attendance_today ? (
                    <Badge status={r.attendance_today} />
                  ) : (
                    <span className="muted">—</span>
                  ),
              },
              {
                title: 'Thao tác',
                render: (r) => {
                  if (!hr || (user!.role !== 'admin' && ['admin', 'hr'].includes(r.role)))
                    return <span className="muted">Chỉ xem</span>;
                  return (
                    <div className="inline-actions">
                      <button
                        className="icon-btn"
                        aria-label={'Sửa ' + r.name}
                        onClick={() => setModal({ type: 'employee', row: r })}
                      >
                        <Pencil size={16} />
                      </button>
                      {user!.role === 'admin' && r.id !== user!.id && (
                        <button
                          className="icon-btn"
                          title="Xóa nhân viên"
                          aria-label={'Xóa ' + r.name}
                          onClick={() => setModal({ type: 'deleteEmployee', row: r })}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </div>
                  );
                },
              },
            ]}
          />
        </div>
      );
    if (page === 'departments')
      return (
        <div className="department-grid">
          {depts.map((d) => (
            <article className="card department-card" key={d.id}>
              <div className="department-head">
                <span className="metric-icon mint">
                  <Building2 size={23} />
                </span>
                {hr && (
                  <div className="inline-actions">
                    <button
                      className="icon-btn"
                      aria-label="Sửa phòng ban"
                      onClick={() => setModal({ type: 'department', row: d })}
                    >
                      <Pencil size={16} />
                    </button>
                    <button
                      className="icon-btn"
                      aria-label="Xóa phòng ban"
                      onClick={() => setModal({ type: 'deleteDepartment', row: d })}
                    >
                      <Trash2 size={16} />
                    </button>
                  </div>
                )}
              </div>
              <h3>{d.name}</h3>
              <p>{d.description || 'Chưa có mô tả'}</p>
              <div className="department-people">
                <Users size={16} />
                {users.filter((u) => u.department_id === d.id && u.active).length} nhân viên trong
                phạm vi xem
              </div>
              <div className="department-manager">
                <small>QUẢN LÝ PHÒNG BAN</small>
                {users.find((u) => u.id === d.manager_id) ? (
                  <Person name={users.find((u) => u.id === d.manager_id)!.name} />
                ) : (
                  <p>Chưa phân công</p>
                )}
              </div>
            </article>
          ))}
          {!depts.length && <Empty />}
        </div>
      );
    if (page === 'shifts')
      return (
        <>
          <div className="department-grid">
            {shifts.map((s) => (
              <article className="card shift-card" key={s.id}>
                <div className="department-head">
                  <span
                    className="metric-icon"
                    style={{ background: s.color + '18', color: s.color }}
                  >
                    <Clock3 size={23} />
                  </span>
                  {hr && (
                    <div className="inline-actions">
                      <button
                        className="icon-btn"
                        aria-label="Sửa ca"
                        onClick={() => setModal({ type: 'shift', row: s })}
                      >
                        <Pencil size={16} />
                      </button>
                      <button
                        className="icon-btn"
                        aria-label={'Xóa ca ' + s.name}
                        title="Xóa ca làm"
                        onClick={() => setModal({ type: 'deleteShift', row: s })}
                      >
                        <Trash2 size={16} />
                      </button>
                    </div>
                  )}
                </div>
                <h3>{s.name}</h3>
                <div className="shift-time">
                  {s.start.slice(0, 5)}
                  <span>—</span>
                  {s.end.slice(0, 5)}
                </div>
                <p>{s.end <= s.start ? 'Kết thúc vào ngày hôm sau' : 'Ca trong ngày'}</p>
                <div className="summary-line">
                  <span>Nghỉ giữa ca</span>
                  <strong>
                    {s.break_start
                      ? `${s.break_start.slice(0, 5)} – ${s.break_end.slice(0, 5)}`
                      : 'Không có'}
                  </strong>
                </div>
                <div className="summary-line">
                  <span>Cho phép đi trễ</span>
                  <strong>10 phút</strong>
                </div>
                <span className={'badge ' + (s.active ? 'present' : 'cancelled')}>
                  <i />
                  {s.active ? 'Đang sử dụng' : 'Ngưng sử dụng'}
                </span>
              </article>
            ))}
          </div>
          {!shifts.length && (
            <section className="card">
              <Empty
                text="Chưa có ca làm việc"
                hint={
                  hr
                    ? 'Thêm ca làm để gán cho nhân viên.'
                    : 'Liên hệ quản trị viên để cập nhật ca của bạn.'
                }
              />
            </section>
          )}
          <div className="card holiday-card">
            <div className="card-head">
              <div>
                <h3>Ngày nghỉ lễ</h3>
                <p>Ngày lễ được ghi chú trong bảng công.</p>
              </div>
              {hr && (
                <button className="btn secondary" onClick={() => setModal({ type: 'holiday' })}>
                  <Plus size={16} />
                  Thêm ngày lễ
                </button>
              )}
            </div>
            <Table
              rows={holidays}
              columns={[
                { title: 'Ngày', render: (r) => vnDate(r.id) },
                { title: 'Tên ngày lễ', render: (r) => r.name },
                {
                  title: 'Thao tác',
                  render: (r) =>
                    hr ? (
                      <button
                        className="icon-btn"
                        aria-label="Xóa ngày lễ"
                        onClick={() => setModal({ type: 'deleteHoliday', row: r })}
                      >
                        <Trash2 size={16} />
                      </button>
                    ) : (
                      '—'
                    ),
                },
              ]}
            />
          </div>
        </>
      );
    if (page === 'requests' || page === 'request-review') {
      const filtered = data.filter(
        (r: Row) => matchSearch(r) && (filter === 'all' || r.status === filter)
      );
      return (
        <div className="card">
          <div className="card-head">
            <div className="tabs">
              {[
                ['all', 'Tất cả'],
                ['pending', 'Chờ duyệt'],
                ['approved', 'Đã duyệt'],
                ['rejected', 'Từ chối'],
              ].map(([v, l]) => (
                <button
                  className={filter === v ? 'selected' : ''}
                  key={v}
                  onClick={() => setFilter(v)}
                >
                  {l}
                  <span>
                    {v === 'all' ? data.length : data.filter((r: Row) => r.status === v).length}
                  </span>
                </button>
              ))}
            </div>
            <SearchBox value={search} onChange={setSearch} />
          </div>
          <Table
            rows={filtered}
            columns={[
              { title: 'Người gửi', render: (r) => <Person name={r.employee_name} /> },
              {
                title: 'Loại đơn',
                render: (r) => (
                  <>
                    <strong>{requestLabels[r.type]}</strong>
                    {r.type === 'leave' && (
                      <small className="block muted">
                        {r.leave_hours} giờ/ngày · {r.paid ? 'Có lương' : 'Không lương'}
                      </small>
                    )}
                  </>
                ),
              },
              {
                title: 'Thời gian',
                render: (r) => (
                  <>
                    {vnDate(r.start_date)}
                    {r.end_date !== r.start_date && (
                      <small className="block">đến {vnDate(r.end_date)}</small>
                    )}
                  </>
                ),
              },
              { title: 'Lý do', render: (r) => <span className="truncate">{r.reason}</span> },
              { title: 'Trạng thái', render: (r) => <Badge status={r.status} /> },
              {
                title: 'Thao tác',
                render: (r) => (
                  <button
                    className="text-link"
                    onClick={() => setModal({ type: 'requestDetail', row: r, dataKey })}
                  >
                    Chi tiết
                    <ChevronRight size={15} />
                  </button>
                ),
              },
            ]}
          />
        </div>
      );
    }
    if (page === 'faces')
      return (
        <>
          <div className="notice face-notice">
            <ScanFace size={22} />
            <div>
              <strong>
                {data.enabled
                  ? 'Nhận diện khuôn mặt đã bật'
                  : 'Nhận diện khuôn mặt chưa bật trên máy chủ'}
              </strong>
              <p>
                InsightFace buffalo_l · cosine ≥ {data.threshold} · tối thiểu 5 mẫu · xác nhận 3
                ảnh. Chưa có chống giả mạo.
              </p>
            </div>
          </div>
          <div className="card">
            <div className="card-head">
              <div>
                <h3>Mẫu khuôn mặt nhân viên</h3>
                <p>Đăng ký khi có sự đồng ý của nhân viên. Mẫu được gắn theo mã nhân viên.</p>
              </div>
              <SearchBox value={search} onChange={setSearch} />
            </div>
            <Table
              rows={data.items.filter(matchSearch)}
              columns={[
                { title: 'Nhân viên', render: (r) => <Person name={r.name} code={r.code} /> },
                {
                  title: 'Số mẫu',
                  render: (r) => (
                    <div className="samples">
                      <div className="sample-progress">
                        <div style={{ width: Math.min((r.samples / 20) * 100, 100) + '%' }} />
                      </div>
                      <span>{r.samples}/20</span>
                    </div>
                  ),
                },
                {
                  title: 'Trạng thái',
                  render: (r) => (
                    <span className={'badge ' + (r.samples >= 5 ? 'present' : 'pending')}>
                      <i />
                      {r.samples >= 5 ? 'Sẵn sàng' : 'Cần đăng ký thêm'}
                    </span>
                  ),
                },
                { title: 'Cập nhật', render: (r) => vnDate(r.updated_at) },
                {
                  title: 'Thao tác',
                  render: (r) => (
                    <div className="inline-actions">
                      <button
                        className="btn secondary compact"
                        disabled={!data.enabled}
                        onClick={() => setModal({ type: 'enroll', row: r })}
                      >
                        <Camera size={15} />
                        Đăng ký
                      </button>
                      {r.samples > 0 && (
                        <button
                          className="icon-btn"
                          aria-label="Xóa mẫu"
                          onClick={() => setModal({ type: 'deleteFace', row: r })}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </div>
                  ),
                },
              ]}
            />
          </div>
        </>
      );
    if (page === 'audit') {
      const auditRows = (data as Row[]).map((row) => ({
        ...row,
        ...presentAudit(row, { users, departments: depts, shifts }),
      }));
      return (
        <div className="card audit-history">
          <div className="card-head">
            <div>
              <h3>Lịch sử thay đổi</h3>
              <p>100 thao tác mới nhất</p>
            </div>
            <SearchBox value={search} onChange={setSearch} />
          </div>
          <Table
            rows={auditRows.filter(matchSearch)}
            columns={[
              { title: 'Người thực hiện', render: (r) => <Person name={r.actor_name} /> },
              {
                title: 'Thao tác',
                render: (r) => (
                  <>
                    <strong>{r.actionLabel}</strong>
                    {r.subject && <small className="block muted">{r.subject}</small>}
                  </>
                ),
              },
              {
                title: 'Thời gian',
                render: (r) => (
                  <span className="audit-time">
                    {vnDate(r.created_at)} · {vnTime(r.created_at)}
                  </span>
                ),
              },
              { title: 'Lý do', render: (r) => r.reason || '—' },
              {
                title: 'Chi tiết',
                render: (r) => (
                  <button
                    className="text-link"
                    onClick={() => setModal({ type: 'auditDetail', row: r })}
                  >
                    Xem chi tiết
                    <ChevronRight size={15} />
                  </button>
                ),
              },
            ]}
          />
        </div>
      );
    }
    return (
      <Empty text="Không tìm thấy trang" hint="Chọn một mục trong thanh điều hướng để tiếp tục." />
    );
  }
  function renderModal() {
    if (!modal) return null;
    const row = modal.row || {};
    let title = '',
      fields: Field[] = [],
      values: Row = {},
      submit: (data: Row) => void = () => {};
    if (modal.type === 'employee') {
      title = row.id ? 'Cập nhật nhân viên' : 'Thêm nhân viên';
      const activeShifts = shifts.filter((shift) => shift.active);
      const defaultShift =
        activeShifts.find((shift) => shift.id === row.default_shift_id) ||
        activeShifts.find((shift) => shift.is_default);
      const shiftOptions = activeShifts.map((shift) => ({
        value: shift.id,
        label: `${shift.name} · ${shift.start.slice(0, 5)}–${shift.end.slice(0, 5)}`,
      }));
      if (!defaultShift)
        shiftOptions.unshift({
          value: '',
          label: activeShifts.length ? 'Chọn ca làm' : 'Chưa có ca làm',
        });
      fields = [
        { name: 'code', label: 'Mã nhân viên', required: !!row.id, readOnly: !row.id },
        { name: 'name', label: 'Họ tên', required: true },
        {
          name: 'username',
          label: 'Tên đăng nhập',
          required: true,
          hint: 'Không dấu, không khoảng trắng. Ví dụ nhanvien01.',
        },
        {
          name: 'password',
          label: row.id ? 'Mật khẩu mới' : 'Mật khẩu',
          type: 'password',
          required: !row.id,
          minLength: minPasswordLength,
          hint: row.id
            ? `Ít nhất ${minPasswordLength} ký tự. Bỏ trống để giữ mật khẩu.`
            : `Ít nhất ${minPasswordLength} ký tự.`,
        },
        {
          name: 'role',
          label: 'Vai trò',
          options: Object.entries(roles)
            .filter(([v]) => user!.role === 'admin' || !['admin', 'hr'].includes(v))
            .map(([value, label]) => ({ value, label })),
        },
        {
          name: 'department_id',
          label: 'Phòng ban',
          options: [blankOption, ...depts.map((d) => ({ value: d.id, label: d.name }))],
        },
        { name: 'title', label: 'Chức danh' },
        { name: 'phone', label: 'Số điện thoại' },
        {
          name: 'default_shift_id',
          label: 'Ca làm mặc định',
          options: shiftOptions,
          required: activeShifts.length > 0,
        },
        { name: 'joined_date', label: 'Ngày vào làm', type: 'date', required: true },
        { name: 'active', label: 'Tài khoản hoạt động', type: 'checkbox' },
      ];
      values = {
        code: 'Tự cấp khi lưu',
        role: 'employee',
        joined_date: todayVN(),
        active: true,
        ...row,
        default_shift_id: defaultShift?.id,
      };
      submit = (d) => {
        if (!row.id) delete d.code;
        if (!d.password) delete d.password;
        d.department_id = d.department_id || null;
        d.default_shift_id = d.default_shift_id || null;
        action('/users' + (row.id ? '/' + row.id : ''), d, row.id ? 'PUT' : 'POST');
      };
    }
    if (modal.type === 'department') {
      title = row.id ? 'Cập nhật phòng ban' : 'Thêm phòng ban';
      fields = [
        { name: 'name', label: 'Tên phòng ban', required: true },
        {
          name: 'manager_id',
          label: 'Quản lý phòng ban',
          options: [
            blankOption,
            ...users
              .filter((u) => u.role === 'manager' && u.active)
              .map((u) => ({ value: u.id, label: u.name })),
          ],
        },
        { name: 'description', label: 'Mô tả', type: 'textarea' },
      ];
      values = row;
      submit = (d) =>
        action(
          '/departments' + (row.id ? '/' + row.id : ''),
          { ...d, manager_id: d.manager_id || null },
          row.id ? 'PUT' : 'POST'
        );
    }
    if (modal.type === 'shift') {
      title = row.id ? 'Cập nhật ca làm' : 'Thêm ca làm';
      fields = [
        { name: 'name', label: 'Tên ca', required: true },
        { name: 'color', label: 'Màu hiển thị', type: 'color' },
        { name: 'start', label: 'Giờ bắt đầu', type: 'time', required: true },
        { name: 'end', label: 'Giờ kết thúc', type: 'time', required: true },
        { name: 'break_start', label: 'Bắt đầu nghỉ giữa ca', type: 'time' },
        { name: 'break_end', label: 'Kết thúc nghỉ giữa ca', type: 'time' },
        { name: 'active', label: 'Đang sử dụng', type: 'checkbox' },
        { name: 'weekdays', label: 'Áp dụng vào các thứ', type: 'weekdays' },
      ];
      values = {
        weekdays: row.id ? [0, 1, 2, 3, 4, 5, 6] : [0, 1, 2, 3, 4],
        start: '08:00',
        end: '17:00',
        break_start: '12:00',
        break_end: '13:00',
        grace_minutes: 5,
        color: '#087f8c',
        ...row,
      };
      submit = (d) =>
        action(
          '/shifts' + (row.id ? '/' + row.id : ''),
          {
            ...d,
            grace_minutes: 10,
            break_start: d.break_start || null,
            break_end: d.break_end || null,
          },
          row.id ? 'PUT' : 'POST'
        );
    }
    if (modal.type === 'holiday') {
      title = 'Thêm ngày nghỉ lễ';
      fields = [
        { name: 'date', label: 'Ngày', type: 'date', required: true },
        { name: 'name', label: 'Tên ngày lễ', required: true },
      ];
      values = { date: todayVN() };
      submit = (d) => action('/holidays', d);
    }
    if (modal.type === 'deleteFace') {
      title = 'Xóa mẫu khuôn mặt của ' + row.name;
      fields = [
        {
          name: 'reason',
          label: 'Lý do xóa mẫu (ít nhất 5 ký tự)',
          type: 'textarea',
          required: true,
        },
      ];
      submit = (d) => action(`/faces/${row.user_id}/delete`, d);
    }
    if (modal.type === 'password') {
      title = 'Đổi mật khẩu';
      fields = [
        { name: 'current_password', label: 'Mật khẩu hiện tại', type: 'password', required: true },
        {
          name: 'new_password',
          label: 'Mật khẩu mới',
          type: 'password',
          required: true,
          minLength: minPasswordLength,
          hint: `Ít nhất ${minPasswordLength} ký tự.`,
        },
      ];
      submit = async (d) => {
        setBusy(true);
        try {
          await write('/auth/password', d);
          setModal(null);
          setUser(null);
          setCsrf('');
          notify('Đã đổi mật khẩu. Vui lòng đăng nhập lại.');
        } catch (e) {
          notify(
            (e as Error).name === 'TimeoutError'
              ? 'Máy chủ phản hồi quá lâu. Kiểm tra FastAPI và thử lại.'
              : (e as Error).message,
            true
          );
        } finally {
          setBusy(false);
        }
      };
    }
    if (fields.length)
      return (
        <Modal title={title} onClose={closeModal}>
          <Editor
            fields={fields}
            values={values}
            busy={busy}
            onSubmit={submit}
            onClose={closeModal}
          />
        </Modal>
      );
    if (['deleteDepartment', 'deleteHoliday', 'deleteShift'].includes(modal.type)) {
      const messages: Record<string, string> = {
        deleteDepartment: `Xóa phòng ban ${row.name}? Chỉ xóa được khi không còn nhân viên.`,
        deleteHoliday: `Xóa ngày lễ ${row.name}?`,
        deleteShift: `Xóa ca ${row.name} khỏi danh mục? Các lượt phân ca đã tạo vẫn có hiệu lực.`,
      };
      return (
        <Modal title="Xác nhận thao tác" onClose={closeModal}>
          <p className="confirm-text">{messages[modal.type]}</p>
          <div className="modal-actions">
            <button className="btn secondary" disabled={busy} onClick={closeModal}>
              Hủy
            </button>
            <button
              className="btn primary"
              disabled={busy}
              onClick={() =>
                action(
                  modal.type === 'deleteDepartment'
                    ? '/departments/' + row.id
                    : modal.type === 'deleteShift'
                      ? '/shifts/' + row.id
                      : '/holidays/' + row.id,
                  {},
                  'DELETE'
                )
              }
            >
              {busy ? 'Đang xử lý…' : 'Xác nhận'}
            </button>
          </div>
        </Modal>
      );
    }
    if (modal.type === 'deleteEmployee' && user?.role === 'admin')
      return (
        <Modal title="Xóa nhân viên" onClose={closeModal}>
          <div className="confirm-text">
            <p>
              Xóa{' '}
              <strong>
                {row.name} ({row.code})
              </strong>{' '}
              khỏi danh sách và thu hồi quyền đăng nhập?
            </p>
            <p className="muted">
              Bạn vẫn có thể tra cứu lịch sử chấm công và đơn từ của nhân viên này.
            </p>
          </div>
          <div className="modal-actions">
            <button className="btn secondary" disabled={busy} onClick={closeModal}>
              Hủy
            </button>
            <button
              className="btn danger"
              disabled={busy}
              onClick={() => action('/users/' + row.id, {}, 'DELETE')}
            >
              {busy ? 'Đang xóa…' : 'Xóa nhân viên'}
            </button>
          </div>
        </Modal>
      );
    if (modal.type === 'newRequest')
      return (
        <Modal title="Tạo đơn đề nghị" onClose={closeModal}>
          <RequestForm busy={busy} onClose={closeModal} onSubmit={(d) => action('/requests', d)} />
        </Modal>
      );
    if (modal.type === 'requestDetail') {
      if (modal.dataKey !== dataKey || !canOpen) return null;
      const canReview =
        page === 'request-review' && hr && row.user_id !== user!.id && row.status === 'pending';
      return (
        <Modal title={requestLabels[row.type]} onClose={closeModal}>
          <div className="request-detail">
            <Person name={row.employee_name} />
            <Badge status={row.status} />
            <dl>
              <dt>Thời gian</dt>
              <dd>
                {vnDate(row.start_date)} — {vnDate(row.end_date)}
              </dd>
              {row.type === 'leave' && (
                <>
                  <dt>Số giờ nghỉ / ngày</dt>
                  <dd>
                    {row.leave_hours} · {row.paid ? 'Hưởng lương' : 'Không hưởng lương'}
                  </dd>
                </>
              )}
              {row.check_in && (
                <>
                  <dt>Khoảng giờ đề nghị</dt>
                  <dd>
                    {vnDate(row.check_in)} {vnTime(row.check_in)} → {vnDate(row.check_out)}{' '}
                    {vnTime(row.check_out)}
                  </dd>
                </>
              )}
              <dt>Lý do</dt>
              <dd>{row.reason}</dd>
              {row.reviewer_name && (
                <>
                  <dt>Người xử lý</dt>
                  <dd>{row.reviewer_name}</dd>
                  <dt>Phản hồi</dt>
                  <dd>{row.review_note}</dd>
                </>
              )}
            </dl>
          </div>
          {canReview ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                const btn = (e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement;
                action(`/requests/${row.id}/decision`, { status: btn.value, note: f.get('note') });
              }}
            >
              <label className="review-label">
                <span>Ý kiến xử lý *</span>
                <textarea
                  name="note"
                  minLength={3}
                  required
                  rows={3}
                  placeholder="Nhập lý do duyệt hoặc từ chối…"
                />
              </label>
              <div className="modal-actions">
                <button className="btn danger" name="decision" value="rejected" disabled={busy}>
                  <X size={16} />
                  Từ chối
                </button>
                <button className="btn primary" name="decision" value="approved" disabled={busy}>
                  <Check size={16} />
                  Phê duyệt
                </button>
              </div>
            </form>
          ) : row.status === 'pending' && row.user_id === user!.id ? (
            <div className="modal-actions">
              <button
                className="btn danger"
                disabled={busy}
                onClick={() => action(`/requests/${row.id}/cancel`, {})}
              >
                Hủy đơn này
              </button>
            </div>
          ) : null}
        </Modal>
      );
    }
    if (modal.type === 'enroll')
      return (
        <Modal title={'Đăng ký khuôn mặt · ' + row.name} onClose={closeModal}>
          {!modal.consented ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setModal({ ...modal, consented: true });
              }}
            >
              <div className="confirm-text">
                <p>
                  Kiểm tra đúng nhân viên{' '}
                  <strong>
                    {row.name} ({row.code})
                  </strong>
                  . Chỉ để một người trước camera.
                </p>
                <label className="consent">
                  <input type="checkbox" required />
                  Tôi xác nhận nhân viên đồng ý lưu mẫu khuôn mặt để chấm công.
                </label>
                <p className="muted small">
                  Không lưu ảnh/video gốc. Vector được lưu trong MongoDB và HR có thể xóa. Chưa có
                  cơ chế chống ảnh/video giả mạo.
                </p>
              </div>
              <div className="modal-actions">
                <button className="btn primary">Mở camera đăng ký</button>
              </div>
            </form>
          ) : (
            <FaceCamera
              userId={row.user_id}
              onDone={() => {
                notify('Đã lưu đủ mẫu khuôn mặt');
                load();
              }}
            />
          )}
        </Modal>
      );
    if (modal.type === 'auditDetail')
      return (
        <Modal title={row.actionLabel} onClose={closeModal}>
          <div className="audit-detail">
            {row.subject && (
              <p>
                <strong>{row.subject}</strong>
              </p>
            )}
            <p className="muted">
              {row.actor_name} · {vnDate(row.created_at)} · {vnTime(row.created_at)}
            </p>
            {row.reason && <p>{row.reason}</p>}
            {row.changes.length ? (
              <Table
                rows={row.changes.map((change: Row) => ({ ...change, id: change.key }))}
                columns={[
                  { title: 'Trường dữ liệu', render: (r) => <strong>{r.label}</strong> },
                  { title: 'Trước thay đổi', render: (r) => r.before },
                  { title: 'Sau thay đổi', render: (r) => r.after },
                ]}
              />
            ) : (
              <p className="muted">{row.emptyDetail}</p>
            )}
          </div>
        </Modal>
      );
    return null;
  }
  const newTypes: Record<string, string> = {
    employees: 'employee',
    departments: 'department',
    shifts: 'shift',
    requests: 'newRequest',
  };
  const newLabels: Record<string, string> = {
    employees: 'Thêm nhân viên',
    departments: 'Thêm phòng ban',
    shifts: 'Thêm ca làm',
    requests: 'Tạo đơn',
  };
  return (
    <div className="workspace">
      <aside className={'sidebar ' + (mobile ? 'open' : '')}>
        <div className="brand">
          <span className="brand-mark">
            <ScanFace size={25} />
          </span>
          <span>
            FaceCam<small>WORKSPACE</small>
          </span>
        </div>
        <div className="workspace-switch">
          <span className="workspace-avatar">F</span>
          <div>
            <strong>Không gian công ty</strong>
            <small>Quản lý chấm công</small>
          </div>
          <ChevronRight size={15} />
        </div>
        <div className="sidebar-navigation">
          <span className="nav-caption">KHÔNG GIAN LÀM VIỆC</span>
          <nav>
            {availablePages.map((n) => (
              <Link
                key={n.path}
                href={'/' + n.path}
                className={page === n.path ? 'nav-link active' : 'nav-link'}
                onClick={() => setMobile(false)}
              >
                <n.icon size={19} />
                <span>{n.label}</span>
                {page === n.path && <span className="nav-active-dot" />}
              </Link>
            ))}
          </nav>
        </div>
        <div className="sidebar-bottom">
          <div className="sidebar-note">
            <ShieldCheck size={20} />
            <p>
              Dữ liệu rõ ràng.
              <br />
              <strong>Đội ngũ an tâm.</strong>
            </p>
          </div>
          <div className="user-info">
            <span className="avatar">{initials(user.name)}</span>
            <div>
              <strong>{user.username}</strong>
              <small>{roles[user.role]}</small>
            </div>
            <button className="icon-btn" onClick={logout} aria-label="Đăng xuất">
              <LogOut size={18} />
            </button>
          </div>
        </div>
      </aside>
      {mobile && (
        <button
          className="sidebar-backdrop"
          aria-label="Đóng menu"
          onClick={() => setMobile(false)}
        />
      )}
      <main className="main">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-btn mobile-menu"
              aria-label="Mở menu"
              onClick={() => setMobile(true)}
            >
              <Menu size={21} />
            </button>
            <span>Không gian làm việc</span>
            <ChevronRight size={14} />
            <strong>{activeTitle}</strong>
          </div>
          <div className="topbar-right">
            <span className="today-label">
              <CalendarDays size={15} />
              {vnDate(todayVN())}
            </span>
            <button
              className="icon-btn"
              aria-label="Đổi mật khẩu"
              title="Đổi mật khẩu"
              onClick={() => setModal({ type: 'password' })}
            >
              <KeyRound size={18} />
            </button>
            <span className="avatar small-avatar">{initials(user.name)}</span>
          </div>
        </header>
        <div className="page-content">
          <div className="page-heading">
            <div>
              <span className="page-kicker">
                FACECAM /{' '}
                {String(navigation.findIndex((n) => n.path === page) + 1).padStart(2, '0')}
              </span>
              <h1>{activeTitle}</h1>
              <p>
                {page === 'shifts' && !hr
                  ? 'Ca làm của bạn theo hồ sơ nhân viên. Chấm đúng giờ từ 30 phút trước đến 10 phút sau giờ bắt đầu ca.'
                  : descriptions[page]}
              </p>
            </div>
            {canOpen && (
              <div className="heading-actions">
                {((page === 'dashboard' && user.role !== 'manager') ||
                  ['requests', 'request-review'].includes(page)) && (
                  <label className="month-picker">
                    <CalendarDays size={16} />
                    <input
                      aria-label="Chọn tháng"
                      type="month"
                      value={month}
                      onChange={(e) => e.target.value && setMonth(e.target.value)}
                    />
                  </label>
                )}
                <button
                  className="icon-btn refresh"
                  title="Tải lại dữ liệu"
                  aria-label="Tải lại dữ liệu"
                  disabled={loading}
                  onClick={load}
                >
                  <RefreshCw size={17} className={loading ? 'spin' : ''} />
                </button>
                {page === 'dashboard' && (
                  <a
                    className="btn primary"
                    href="facecam-kiosk://open"
                    title="Mở camera chấm công trên máy này"
                  >
                    <Camera size={17} />
                    Chấm công
                  </a>
                )}
                {newTypes[page] && (page === 'requests' || hr) && (
                  <button
                    className="btn primary"
                    disabled={page === 'employees' && (loading || !data)}
                    onClick={() => setModal({ type: newTypes[page] })}
                  >
                    <Plus size={17} />
                    {newLabels[page]}
                  </button>
                )}
              </div>
            )}
          </div>
          {canOpen && loadError ? (
            <div className="card error-state">
              <AlertCircle />
              <h3>Chưa tải được dữ liệu</h3>
              <p>{loadError}</p>
              <button className="btn primary" onClick={load}>
                Thử lại
              </button>
            </div>
          ) : (
            content()
          )}
          <footer className="page-footer">
            <span>FaceCam Attendance</span>
            <span>Múi giờ Việt Nam · UTC+7</span>
          </footer>
        </div>
      </main>
      {renderModal()}
      {toast && (
        <div className={'toast ' + (toast.error ? 'error' : '')} role="alert">
          {toast.error ? <AlertCircle size={19} /> : <CheckCircle2 size={19} />}
          <span>{toast.text}</span>
          <button aria-label="Đóng thông báo" onClick={() => setToast(null)}>
            <X size={16} />
          </button>
        </div>
      )}
    </div>
  );
}

function RequestForm({
  busy,
  onClose,
  onSubmit,
}: {
  busy: boolean;
  onClose: () => void;
  onSubmit: (data: Row) => void;
}) {
  const [type, setType] = useState('leave');
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const start = String(f.get('start_date'));
        const end = String(f.get('end_date') || start);
        const cin = f.get('check_in'),
          cout = f.get('check_out');
        onSubmit({
          type,
          start_date: start,
          end_date: end,
          reason: f.get('reason'),
          paid: f.get('paid') === 'on',
          leave_hours: Number(f.get('leave_hours') || 8),
          check_in: cin ? new Date(cin + '+07:00').toISOString() : null,
          check_out: cout ? new Date(cout + '+07:00').toISOString() : null,
        });
      }}
    >
      <div className="form-grid">
        <label className="wide">
          <span>Loại đơn *</span>
          <select value={type} onChange={(e) => setType(e.target.value)}>
            {Object.entries(requestLabels).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>
            {['correction', 'overtime'].includes(type) ? 'Ngày của ca làm *' : 'Từ ngày *'}
          </span>
          <input name="start_date" type="date" required defaultValue={todayVN()} />
        </label>
        {!['correction', 'overtime'].includes(type) && (
          <label>
            <span>Đến ngày *</span>
            <input name="end_date" type="date" required defaultValue={todayVN()} />
          </label>
        )}
        {type === 'leave' && (
          <>
            <label>
              <span>Số giờ nghỉ mỗi ngày *</span>
              <input
                name="leave_hours"
                type="number"
                min="0.5"
                max="16"
                step="0.5"
                defaultValue="8"
                required
              />
            </label>
            <label>
              <span>Nghỉ hưởng lương</span>
              <input className="checkbox" name="paid" type="checkbox" defaultChecked />
            </label>
          </>
        )}
        {['correction', 'overtime'].includes(type) && (
          <>
            <label>
              <span>Giờ bắt đầu (giờ Việt Nam) *</span>
              <input name="check_in" type="datetime-local" required />
            </label>
            <label>
              <span>Giờ kết thúc (giờ Việt Nam) *</span>
              <input name="check_out" type="datetime-local" required />
            </label>
          </>
        )}
        <label className="wide">
          <span>Lý do đề nghị *</span>
          <textarea
            name="reason"
            rows={4}
            minLength={5}
            maxLength={1000}
            required
            placeholder="Mô tả lý do để người quản lý xem xét…"
          />
        </label>
      </div>
      {['remote', 'business', 'late_early'].includes(type) && (
        <p className="modal-note">
          Đơn này ghi nhận phê duyệt. Bạn vẫn cần chấm công hoặc gửi đơn bổ sung; hệ thống không tự
          tạo giờ làm.
        </p>
      )}
      <div className="modal-actions">
        <button type="button" className="btn secondary" onClick={onClose}>
          Hủy
        </button>
        <button className="btn primary" disabled={busy}>
          {busy ? 'Đang gửi…' : 'Gửi đề nghị'}
          <ArrowRight size={16} />
        </button>
      </div>
    </form>
  );
}
