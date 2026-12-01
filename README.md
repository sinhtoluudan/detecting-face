# FaceCam Attendance

## 1. Lệnh chạy đồ án

### Chạy web bằng Docker

Mở PowerShell tại thư mục gốc repo:

```powershell
cd "C:\Do An Python\web"
.\web\start-docker.bat
```

Mở web tại <http://localhost:3000>. API tại <http://localhost:8000/docs>.
Lần đầu chạy, script tạo `web/.env` từ `.env.example` nếu chưa có. API cần Internet
lần đầu để tải model nhận diện khuôn mặt.

### Cài kiosk lần đầu và bật nút mở camera từ web

Chạy Docker trước để tạo `web/.env`, sau đó chạy:

```powershell
cd "C:\Do An Python\web"
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\web\desktop\Bat-may-cham-cong.ps1 -CaiDat -DangKyLienKet
```

Nạp khóa kiosk mới vào API:

```powershell
cd "C:\Do An Python\web\web"
docker compose up -d --force-recreate api
```

Sau đó đăng nhập web và bấm **Chấm công** để Windows mở kiosk. Nếu kiosk đã cài,
chỉ cần đăng ký lại liên kết bằng:

```powershell
cd "C:\Do An Python\web"
.\web\desktop\Bat-may-cham-cong.ps1 -DangKyLienKet
```

### Mở kiosk riêng, không dùng nút trên web

Yêu cầu: kiosk đã cài và Docker/API đang chạy.

```powershell
cd "C:\Do An Python\web"
$env:FACECAM_KIOSK_KEY = (Get-Content -Raw (Join-Path $env:LOCALAPPDATA "FaceCam-Kiosk\facecam-kiosk.key")).Trim()
& (Join-Path $env:LOCALAPPDATA "FaceCam-Kiosk\venv\Scripts\python.exe") ".\web\desktop\FaceCam-May-Chung.py"
```

Chọn **Vào ca** hoặc **Ra ca**, chọn camera (mặc định `0`) rồi bấm **Bật camera**.

### Dừng Docker

```powershell
cd "C:\Do An Python\web\web"
docker compose down
```

Không thêm `-v` nếu muốn giữ dữ liệu MongoDB.

## 2. Tổng quát chức năng đồ án

FaceCam Attendance quản lý nhân viên và chấm công theo ca bằng khuôn mặt. Đồ án gồm
giao diện web Next.js, API FastAPI và MongoDB chạy bằng Docker Compose; ứng dụng
kiosk Python/Tkinter chạy riêng trên Windows.

### Các mục chức năng trên web

| Mục | Ai sử dụng | Chức năng |
| --- | --- | --- |
| Tổng quan | Mọi vai trò | Xem thông tin công và đơn; nút **Chấm công** mở kiosk. |
| Đi làm theo ngày | Admin, HR, Quản lý | Xem chấm công theo ngày; Quản lý chỉ xem phạm vi phòng mình. |
| Nhân viên | Admin, HR, Quản lý | Xem danh sách theo quyền; Admin/HR quản lý tài khoản và ca mặc định. |
| Phòng ban | Admin, HR | Thêm, sửa, xóa phòng ban và chọn quản lý phòng. |
| Ca làm việc | Mọi vai trò | Admin/HR quản lý ca và ngày lễ; nhân viên, quản lý xem ca của mình. |
| Đơn từ | Mọi vai trò | Gửi, xem và hủy đơn của bản thân. |
| Duyệt đơn | Admin, HR | Duyệt hoặc từ chối đơn; không tự duyệt đơn của mình. |
| Hồ sơ khuôn mặt | Admin, HR | Đăng ký mẫu mặt bằng camera web (cần xác nhận đồng ý) hoặc xóa hồ sơ. |
| Lịch sử thao tác | Admin, HR | Xem các thay đổi quan trọng và người thực hiện. |
| Kiosk chấm công | Nhân viên | Chọn vào/ra ca, bật camera và gửi ảnh để chấm công. |

### Backend và dữ liệu

- API xác thực tài khoản, kiểm tra quyền, xử lý đơn và nghiệp vụ ca/chấm công.
- Khi đăng ký khuôn mặt, API dùng InsightFace tạo vector; không lưu ảnh gốc.
- Khi chấm công, kiosk gửi ảnh và khóa riêng tới API. API nhận diện, kiểm tra ca
  rồi ghi kết quả vào MongoDB. Cần ít nhất 5 mẫu khuôn mặt đã đăng ký.
- API có chức năng xuất Excel và chốt/mở bảng công tháng, nhưng hiện chưa có màn
  hình tương ứng trên web.
- Xóa nhân viên là xóa mềm; xóa nhân viên không tự xóa hồ sơ khuôn mặt.

### Luồng hoạt động

```text
Trình duyệt → Next.js → FastAPI → MongoDB
Kiosk Windows → FastAPI → MongoDB
```

Camera trên web chỉ dùng để Admin/HR đăng ký khuôn mặt. Nút chấm công trên web
chỉ mở kiosk; model nhận diện chạy ở API, không chạy trong kiosk. Hệ thống hiện
chưa có cơ chế chống giả mạo bằng ảnh hoặc video.

## 3. Công nghệ và file chính

| Phần | Công nghệ / file | Vai trò |
| --- | --- | --- |
| Frontend | Next.js, React, TypeScript; `web/frontend/components/AttendanceApp.tsx` | Giao diện và các mục chức năng. |
| Gọi API | `web/frontend/lib/api.ts`, `web/frontend/next.config.mjs` | Gửi yêu cầu từ web và chuyển tiếp `/api`. |
| Backend | FastAPI, Python 3.11; `web/backend/app/routes_*.py` | API đăng nhập, nhân sự, chấm công, đơn từ và hồ sơ mặt. |
| Nghiệp vụ | `web/backend/app/services.py`, `web/backend/app/calculations.py` | Xử lý ca, chấm công và tính công. |
| Nhận diện | `web/backend/app/face_service.py`, `web/core.py` | API trích vector; `core.py` so khớp khuôn mặt. |
| Kiosk | `web/desktop/FaceCam-May-Chung.py` | Ứng dụng Windows chụp và gửi ảnh chấm công. |
| Cài kiosk | `web/desktop/Bat-may-cham-cong.ps1` | Cài thư viện, tạo khóa và đăng ký liên kết Windows. |
| Cấu hình Docker | `web/compose.yaml`, `web/.env.example`, `web/start-docker.bat` | Chạy MongoDB, API và frontend. |

### Tài khoản demo

Khi database trống và `SEED_DEMO=true`, ứng dụng tạo các tài khoản demo. Mật khẩu
lấy từ `DEMO_PASSWORD` trong `web/.env` (giá trị mặc định xem trong
`web/.env.example`). Chỉ dùng tài khoản và mật khẩu demo để thử nghiệm.

## 4. Kiểm thử (tùy chọn)

```powershell
cd "C:\Do An Python\web"
py -3.11 -m pip install -r web/requirements.txt -r web/backend/requirements-dev.txt
py -3.11 -m pytest web/backend/tests -q
cd "C:\Do An Python\web\web"
py -3.11 -m unittest discover -s tests -v
```
