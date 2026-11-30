"""Windows webcam client for the shared attendance API."""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Empty, Queue
import sys
from threading import Event
import time
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4
import webbrowser

from PIL import Image, ImageTk

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
from camera import CaptureLoop

BG = '#0b1c32'
PANEL = '#122b45'
VIDEO = '#081627'
TEXT = '#f0f7ff'
MUTED = '#acc3d9'
CYAN = '#77e1fa'
GREEN = '#84edbd'
AMBER = '#ffcf88'
ACTION_LABELS = {'in': 'Vào ca', 'out': 'Ra ca'}
WINDOW_SIGNAL = r'Local\FaceCam.Kiosk.Open'


class WindowsLaunch:
    """Keep one camera window per Windows session and forward repeat clicks to it."""

    def __init__(self):
        from ctypes import WinDLL, WinError, get_last_error
        from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR

        api = WinDLL('kernel32', use_last_error=True)
        api.CreateEventW.argtypes = [HANDLE, BOOL, BOOL, LPCWSTR]
        api.CreateEventW.restype = HANDLE
        api.CreateMutexW.argtypes = [HANDLE, BOOL, LPCWSTR]
        api.CreateMutexW.restype = HANDLE
        api.SetEvent.argtypes = [HANDLE]
        api.WaitForSingleObject.argtypes = [HANDLE, DWORD]
        api.CloseHandle.argtypes = [HANDLE]
        self.api = api
        self.event = api.CreateEventW(None, False, False, WINDOW_SIGNAL + '.request')
        if not self.event:
            raise WinError(get_last_error())
        self.instance = api.CreateMutexW(None, False, WINDOW_SIGNAL + '.window')
        error = get_last_error()
        if not self.instance:
            api.CloseHandle(self.event)
            raise WinError(error)
        self.already_running = error == 183  # ERROR_ALREADY_EXISTS

    def request_open(self):
        self.api.SetEvent(self.event)

    def should_open(self):
        return self.api.WaitForSingleObject(self.event, 0) == 0

    def close(self):
        self.api.CloseHandle(self.instance)
        self.api.CloseHandle(self.event)


class SharedCamera:
    def __init__(self, root, key):
        self.root = root
        self.key = key
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.next_scan = 0
        self.worker = None
        self.frame = None
        self.preview_photo = None
        self.success = False
        self.compact = None
        self.attempt_id = uuid4().hex
        self.config = json.loads((WEB / 'config.json').read_text(encoding='utf-8-sig'))
        self.index = tk.StringVar(value=str(self.config['camera_index']))
        self.action = tk.StringVar(value='in')

        root.title('FaceCam · Máy chấm công chung')
        root.configure(bg=BG)
        root.geometry('1060x660')
        root.minsize(480, 640)

        header = tk.Frame(root, bg=BG)
        header.pack(fill='x', padx=20, pady=(14, 8))
        self.label(header, 'FaceCam · Chấm công khuôn mặt', bg=BG, size=17, bold=True).pack(
            anchor='w'
        )
        controls = tk.Frame(header, bg=BG)
        controls.pack(fill='x', pady=(8, 0))
        self.label(controls, 'Camera', bg=BG, fg=MUTED).pack(side='left')
        ttk.Spinbox(controls, from_=0, to=10, width=3, textvariable=self.index).pack(
            side='left', padx=6
        )
        self.start_button = ttk.Button(controls, text='Bật camera', command=self.start)
        self.start_button.pack(side='left', padx=3)
        self.stop_button = ttk.Button(
            controls, text='Tắt camera', command=self.stop, state='disabled'
        )
        self.stop_button.pack(side='left', padx=3)

        self.content = tk.Frame(root, bg=BG)
        self.content.pack(fill='both', expand=True, padx=20, pady=(4, 16))
        self.left = tk.Frame(self.content, bg=PANEL)
        self.preview = tk.Canvas(
            self.left,
            bg=VIDEO,
            highlightthickness=1,
            highlightbackground='#2f7194',
            width=1,
            height=1,
        )
        self.preview.pack(fill='both', expand=True, padx=12, pady=(12, 6))
        self.preview.bind('<Configure>', self.draw_preview)
        self.label(self.left, 'Đưa khuôn mặt vào giữa khung', size=13, bold=True).pack()
        self.label(self.left, 'Nhìn thẳng và giữ yên để hệ thống xác nhận.', fg=MUTED).pack(
            pady=(1, 10)
        )

        self.right = tk.Frame(self.content, bg=PANEL)
        modes = tk.Frame(self.right, bg=PANEL)
        modes.pack(pady=(12, 0))
        self.mode_buttons = []
        for action, title in ACTION_LABELS.items():
            button = tk.Radiobutton(
                modes,
                text=title,
                variable=self.action,
                value=action,
                command=self.change_mode,
                indicatoron=False,
                width=10,
                bg=VIDEO,
                fg=TEXT,
                activebackground='#245471',
                activeforeground=TEXT,
                selectcolor='#235570',
                disabledforeground=MUTED,
                relief='flat',
                padx=6,
                pady=4,
            )
            button.pack(side='left', padx=3)
            self.mode_buttons.append(button)

        self.result = tk.Frame(self.right, bg=PANEL)
        self.result.pack(fill='both', expand=True, padx=14, pady=5)
        summary = tk.Frame(self.result, bg=PANEL)
        summary.place(relx=0.5, rely=0.5, relwidth=1, anchor='center')
        self.icon = tk.Canvas(summary, bg=PANEL, width=52, height=52, highlightthickness=0)
        self.icon.pack()
        self.heading = self.label(summary, '', size=16, bold=True)
        self.heading.pack(fill='x', pady=(4, 2))
        self.details = self.label(summary, '', fg=MUTED)
        self.details.pack(fill='x')
        self.result.bind('<Configure>', self.wrap_result)

        ttk.Button(
            self.right,
            text='Hồ sơ khuôn mặt',
            command=lambda: webbrowser.open('http://localhost:3000/faces'),
        ).pack(pady=(0, 10))
        self.set_status('off', 'Camera chưa bật', 'Chọn Vào ca hoặc Ra ca, rồi bật camera.')
        root.bind('<Configure>', self.layout)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.timer = root.after(30, self.poll)

    @staticmethod
    def label(parent, text, *, bg=PANEL, fg=TEXT, size=11, bold=False):
        return tk.Label(
            parent,
            text=text,
            bg=bg,
            fg=fg,
            justify='center',
            font=('Segoe UI', size, 'bold' if bold else 'normal'),
        )

    def layout(self, event):
        if event.widget != self.root:
            return
        compact = event.width < 760
        if compact == self.compact:
            return
        self.compact = compact
        self.content.columnconfigure(0, weight=1 if compact else 3, minsize=0)
        self.content.columnconfigure(1, weight=0 if compact else 2, minsize=0 if compact else 300)
        self.content.rowconfigure(0, weight=1)
        self.content.rowconfigure(1, weight=0, minsize=300 if compact else 0)
        self.left.grid(
            row=0,
            column=0,
            sticky='nsew',
            padx=(0, 0 if compact else 14),
            pady=(0, 10 if compact else 0),
        )
        self.right.grid(row=int(compact), column=int(not compact), sticky='nsew')

    def wrap_result(self, event):
        width = max(1, event.width - 6)
        self.heading.configure(wraplength=width)
        self.details.configure(wraplength=width)

    def set_status(self, state, heading, details):
        self.success = state == 'success'
        color = GREEN if self.success else AMBER if state == 'warning' else CYAN
        self.heading.configure(text=heading, fg=color)
        self.details.configure(text=details)
        self.icon.delete('all')
        self.icon.create_oval(2, 2, 50, 50, fill='#173a55', outline=color)
        if self.success:
            self.icon.create_line(15, 26, 23, 34, 37, 19, fill=color, width=3)
        elif state == 'warning':
            self.icon.create_text(26, 26, text='!', fill=color, font=('Segoe UI', 17, 'bold'))
        else:
            self.icon.create_oval(21, 13, 31, 23, outline=color, width=2)
            self.icon.create_arc(
                15, 26, 37, 45, start=0, extent=180, style='arc', outline=color, width=2
            )

    def change_mode(self):
        self.attempt_id = uuid4().hex
        if self.frame is not None:
            self.waiting()
            self.next_scan = time.monotonic()
        elif self.worker is None:
            self.set_status(
                'off', 'Camera chưa bật', 'Bật camera để chấm ' + self.action_title().lower() + '.'
            )

    def action_title(self):
        return ACTION_LABELS[self.action.get()]

    def waiting(self):
        self.set_status(
            'waiting', 'Đang chờ nhận diện', f'{self.action_title()} · Đưa một khuôn mặt vào khung.'
        )

    def start(self):
        if self.worker is not None:
            return
        try:
            index = int(self.index.get())
            if not 0 <= index <= 10:
                raise ValueError
        except ValueError:
            self.set_status('warning', 'Chỉ số camera không hợp lệ', 'Chọn số từ 0 đến 10.')
            return
        self.frames = Queue(maxsize=1)
        self.events = Queue()
        self.worker = CaptureLoop(index, self.config, Event(), self.frames, self.events)
        self.attempt_id = uuid4().hex
        self.start_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.set_status('waiting', 'Đang mở camera', 'Chờ hình trực tiếp xuất hiện.')
        self.next_scan = 0
        self.worker.start()

    def stop(self):
        if self.worker:
            self.worker.stop_event.set()
        self.attempt_id = uuid4().hex
        self.clear_preview()
        self.stop_button.configure(state='disabled')
        self.set_status('off', 'Camera đã tắt', 'Bật camera để chấm công tiếp.')

    def clear_preview(self):
        self.frame = None
        self.draw_preview()

    def poll(self):
        if self.pending and self.pending.done():
            pending = self.pending
            self.pending = None
            if (
                self.worker
                and not self.worker.stop_event.is_set()
                and self.pending_id == self.attempt_id
            ):
                self.show_result(*pending.result())
            for button in self.mode_buttons:
                button.configure(state='normal')

        if self.worker:
            try:
                while True:
                    kind, message = self.events.get_nowait()
                    if kind == 'error':
                        self.set_status('warning', 'Lỗi camera', message.split(': ', 1)[-1])
            except Empty:
                pass
            if self.worker.stop_event.is_set():
                if self.frame is not None:
                    self.clear_preview()
                self.stop_button.configure(state='disabled')
                if not self.worker.is_alive():
                    self.worker = None
                    self.start_button.configure(state='normal')
            else:
                self.update_live()

        self.timer = self.root.after(30, self.poll)

    def update_live(self):
        try:
            frame = self.frames.get_nowait()
        except Empty:
            return
        if self.frame is None:
            self.waiting()
        self.frame = Image.fromarray(frame['rgb'])
        self.draw_preview()
        if self.pending is None and time.monotonic() >= self.next_scan:
            if self.success:
                self.waiting()
            self.pending_id = self.attempt_id
            self.pending = self.pool.submit(
                self.scan, self.frame, self.action.get(), self.attempt_id
            )
            for button in self.mode_buttons:
                button.configure(state='disabled')
            self.set_status(
                'working', 'Đang xử lý', f'{self.action_title()} · Giữ mặt trong khung.'
            )

    def draw_preview(self, _event=None):
        self.preview.delete('all')
        width, height = self.preview.winfo_width(), self.preview.winfo_height()
        cx, cy = width / 2, height / 2
        if self.frame is None:
            self.preview_photo = None
            self.preview.create_text(
                cx, cy, text='Camera trực tiếp', fill=MUTED, font=('Segoe UI', 12)
            )
            return
        live = self.frame.copy()
        live.thumbnail((max(1, width - 2), max(1, height - 2)), Image.Resampling.BILINEAR)
        self.preview_photo = ImageTk.PhotoImage(live)
        self.preview.create_image(cx, cy, image=self.preview_photo)
        # Keep the guide within the visible video, including when the window is narrow.
        half_width, half_height = live.width * 0.23, live.height * 0.36
        color = GREEN if self.success else CYAN
        self.preview.create_rectangle(
            cx - half_width,
            cy - half_height,
            cx + half_width,
            cy + half_height,
            outline=color,
            dash=(5, 5),
            width=2,
        )
        arm = min(18, half_width / 2, half_height / 2)
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            x, y = cx + dx * half_width, cy + dy * half_height
            self.preview.create_line(x - dx * arm, y, x, y, x, y - dy * arm, fill=color, width=3)

    def show_result(self, code, result):
        self.next_scan = time.monotonic() + 1.5
        message = result['message']
        if code == 200 and result.get('confirmed') and result.get('employee'):
            employee = result['employee']
            employee_code = f" · Mã {employee['code']}" if employee.get('code') else ''
            shift = f" · {result['shift_name']}" if result.get('shift_name') else ''
            lines = [
                f"{employee['name']}{employee_code}",
                f"Lượt vào · {result['status_label']}{shift}",
            ]
            for field, label in (('check_in', 'Giờ vào'), ('check_out', 'Giờ ra')):
                if result.get(field):
                    stamp = datetime.fromisoformat(result[field])
                    lines.append(f"{label}  {stamp:%H:%M:%S · %d/%m/%Y}")
            self.set_status('success', f'{self.action_title()} thành công', '\n'.join(lines))
            self.next_scan = time.monotonic() + 5
        elif code == 200 and result.get('confirmed'):
            self.set_status('success', 'Chấm công thành công', message)
            self.next_scan = time.monotonic() + 5
        elif code == 200:
            self.set_status('working', 'Đang xác nhận khuôn mặt', message)
        elif code == 422:
            self.set_status('waiting', 'Đang chờ nhận diện', message)
        else:
            title = 'Chưa thể ghi chấm công' if code == 409 else 'Lỗi kết nối hoặc máy chủ'
            self.set_status('warning', title, message)

    def scan(self, frame, action, attempt_id):
        image = frame.copy()
        image.thumbnail((640, 480))
        buffer = BytesIO()
        image.save(buffer, format='JPEG', quality=88)
        data = json.dumps(
            {
                'image': base64.b64encode(buffer.getvalue()).decode('ascii'),
                'action': action,
                'attempt_id': attempt_id,
            }
        ).encode()
        request = Request(
            'http://127.0.0.1:8000/api/faces/kiosk/punch',
            data=data,
            headers={
                'Content-Type': 'application/json',
                'X-FaceCam-Kiosk': self.key,
            },
        )
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=95) as response:
                result = json.load(response)
                if not isinstance(result, dict) or not isinstance(result.get('message'), str):
                    raise ValueError('Invalid FaceCam response')
                return response.status, result
        except HTTPError as exc:
            try:
                with exc:
                    result = json.load(exc)
                if isinstance(result, dict) and isinstance(result.get('detail'), str):
                    return exc.code, {'message': result['detail']}
            except (ValueError, OSError):
                pass
            return exc.code, {
                'message': f'Máy chủ trả lỗi {exc.code}. Kiểm tra phiên bản API FaceCam.'
            }
        except (URLError, OSError):
            return 0, {'message': 'Chưa kết nối được máy chủ FaceCam ở cổng 8000.'}
        except ValueError:
            return 0, {'message': 'Máy chủ FaceCam trả dữ liệu không hợp lệ.'}

    def close(self):
        self.root.after_cancel(self.timer)
        if self.worker:
            self.worker.stop_event.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def launch_camera(from_web=False):
    key = os.environ.get('FACECAM_KIOSK_KEY')
    if not key and from_web and os.environ.get('LOCALAPPDATA'):
        path = Path(os.environ['LOCALAPPDATA']) / 'FaceCam-Kiosk' / 'facecam-kiosk.key'
        try:
            key = path.read_text(encoding='utf-8-sig').strip()
        except OSError:
            pass
    if not key:
        message = 'Hãy mở bằng Bat-may-cham-cong.ps1 để thiết lập máy chấm công.'
        if from_web:
            messagebox.showerror('FaceCam', message)
            return
        raise SystemExit(message)

    link = WindowsLaunch() if sys.platform == 'win32' else None
    try:
        if link and link.already_running:
            if from_web:
                link.request_open()
            return

        root = tk.Tk()
        camera = SharedCamera(root, key)

        def open_camera():
            root.deiconify()
            root.lift()
            root.focus_force()
            camera.start()

        def check_web_request():
            if link.should_open():
                open_camera()
            root.after(300, check_web_request)

        if from_web:
            root.after_idle(open_camera)
        if link:
            root.after(300, check_web_request)
        root.mainloop()
    finally:
        if link:
            link.close()


if __name__ == '__main__':
    launch_camera('--from-web' in sys.argv[1:])
