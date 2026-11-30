'use client';
import { useEffect, useRef, useState } from 'react';
import { Camera, CheckCircle2, VideoOff } from 'lucide-react';
import { write } from '@/lib/api';
export default function FaceCamera({
  userId,
  onDone,
}: {
  userId: string;
  onDone: () => void;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const [message, setMessage] = useState('Đang mở camera…'),
    [count, setCount] = useState(0),
    [done, setDone] = useState(false),
    [error, setError] = useState(false);
  useEffect(() => {
    let cancelled = false;
    let stopped = false;
    let stream: MediaStream | null = null;
    let timer: ReturnType<typeof setTimeout>;
    const started = Date.now();
    const canvas = document.createElement('canvas');
    canvas.width = 640;
    const context = canvas.getContext('2d');
    if (!context) {
      setError(true);
      setMessage('Trình duyệt không thể xử lý ảnh từ camera.');
      return;
    }
    const stop = () => {
      stopped = true;
      stream?.getTracks().forEach((t) => t.stop());
      stream = null;
    };
    const frame = async () => {
      if (cancelled || stopped || !video.current) return;
      if (Date.now() - started > 180000) {
        setMessage('Đã hết thời gian camera. Đóng và mở lại để tiếp tục.');
        stop();
        return;
      }
      if (!video.current.videoWidth) {
        timer = setTimeout(frame, 500);
        return;
      }
      const height = Math.round(
        (canvas.width * video.current.videoHeight) / video.current.videoWidth
      );
      if (canvas.height !== height) canvas.height = height;
      context.drawImage(video.current, 0, 0, canvas.width, canvas.height);
      const image = canvas.toDataURL('image/jpeg', 0.85);
      try {
        const result = await write(`/faces/${userId}/enroll`, { image, consent: true });
        if (cancelled) return;
        setError(false);
        setCount(result.samples);
        setMessage(result.message);
        if (result.samples >= 20) {
          setDone(true);
          stop();
          onDone();
          return;
        }
      } catch (e) {
        if (cancelled) return;
        const err = e as Error & { status: number };
        setMessage(err.message);
        setError(true);
        if ([401, 403, 503, 429].includes(err.status)) {
          stop();
          return;
        }
      }
      if (!cancelled && !stopped) timer = setTimeout(frame, 1300);
    };
    async function start() {
      try {
        if (!navigator.mediaDevices)
          throw new Error('Camera cần localhost hoặc HTTPS. Hãy mở web trên localhost:3000.');
        const media = await navigator.mediaDevices.getUserMedia({
          video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
          audio: false,
        });
        if (cancelled) {
          media.getTracks().forEach((t) => t.stop());
          return;
        }
        stream = media;
        video.current!.srcObject = media;
        await video.current!.play();
        if (cancelled) return;
        setMessage('Nhìn thẳng rồi xoay nhẹ. Hệ thống tự lưu các mẫu khác nhau.');
        timer = setTimeout(frame, 1200);
      } catch (e) {
        if (!cancelled) {
          setError(true);
          setMessage((e as Error).message);
          stop();
        }
      }
    }
    start();
    return () => {
      cancelled = true;
      clearTimeout(timer);
      stop();
    };
    // Camera session is intentionally fixed until this component is unmounted.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <div className="camera-panel">
      <div className="camera-stage">
        <video ref={video} playsInline muted />
        <div className={'face-guide ' + (done ? 'success' : '')} />
        <div className="camera-label">
          {done ? <CheckCircle2 size={16} /> : <Camera size={16} />}{' '}
          Đăng ký mẫu
        </div>
      </div>
      <div className={'camera-message ' + (error ? 'error' : '')} role="status">
        {done && <CheckCircle2 />}
        <p>{message}</p>
      </div>
      <div className="sample-progress">
        <div style={{ width: `${Math.min(100, (count / 20) * 100)}%` }} />
      </div>
      <p className="muted small">
        {count} mẫu · tối thiểu 5 · mục tiêu 20
      </p>
      <div className="notice">
        <VideoOff size={17} />
        <span>Không lưu ảnh/video gốc. Bản này chưa có chống giả mạo bằng ảnh hoặc video.</span>
      </div>
    </div>
  );
}
