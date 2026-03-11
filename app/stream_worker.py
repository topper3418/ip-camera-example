import threading
import time
import cv2
from app.config import env_float, env_int, sanitize_url
from app.stream_capture import try_open_capture

class IPCameraStream:
    def __init__(self, stream_urls: list[str], target_fps: float, jpeg_quality: int) -> None:
        self.stream_urls = [u for u in stream_urls if u.strip()]
        if not self.stream_urls:
            raise ValueError("At least one stream URL is required")
        self.stream_url = self.stream_urls[0]
        self.target_fps = max(1.0, target_fps)
        self.jpeg_quality = max(20, min(95, jpeg_quality))
        self._capture: cv2.VideoCapture | None = None
        self._latest_jpeg: bytes | None = None
        self._lock = threading.Lock()
        self._running = False
        self._reader_thread: threading.Thread | None = None
        self._last_emit = 0.0
        self._frame_id = 0
        self._raw_id = 0
        self._raw_ts = 0.0
        self._active_viewers = 0
        self._selected_url = None
        self._last_error = None
        self._next_retry_time = 0.0
        self.connected = False
        self._drop_frames = max(0, env_int("LATENCY_DROP_FRAMES", 1))

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader_thread.start()

    def stop(self) -> None:
        self._running = False
        if self._reader_thread and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=2)
        self._release_capture()

    def register_viewer(self) -> None:
        with self._lock:
            self._active_viewers += 1

    def unregister_viewer(self) -> None:
        with self._lock:
            self._active_viewers = max(0, self._active_viewers - 1)

    def get_frame(self) -> tuple[bytes | None, int]:
        with self._lock:
            return self._latest_jpeg, self._frame_id

    def status(self) -> dict:
        with self._lock:
            age = round((time.time() - self._raw_ts) * 1000.0, 2) if self._raw_ts > 0 else None
            return {"connected": self.connected, "processing_frame_id": self._raw_id, "processing_frame_age_ms": age, "selected_url": sanitize_url(self._selected_url or self.stream_url), "error": self._last_error}

    def _release_capture(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None

    def _open_capture(self) -> bool:
        self._release_capture()
        cap, selected_url, error = try_open_capture(self.stream_urls)
        self._capture, self._selected_url, self._last_error = cap, selected_url, error
        self.connected = cap is not None
        return self.connected

    def _reader_loop(self) -> None:
        retry_delay = max(1.0, env_float("CAMERA_RETRY_DELAY_SEC", 4.0))
        while self._running:
            if time.monotonic() < self._next_retry_time:
                time.sleep(0.2); continue
            if self._capture is None and not self._open_capture():
                self._next_retry_time = time.monotonic() + retry_delay; time.sleep(0.2); continue
            ok, frame = self._capture.read() if self._capture is not None else (False, None)
            if not ok:
                self.connected = False; self._last_error = "Stream read failed; reconnecting"
                self._release_capture(); self._next_retry_time = time.monotonic() + retry_delay; time.sleep(0.2); continue
            for _ in range(self._drop_frames):
                if self._capture is None or not self._capture.grab():
                    break
            if self._capture is not None:
                latest_ok, latest = self._capture.retrieve()
                if latest_ok and latest is not None:
                    frame = latest
            with self._lock:
                self._raw_id += 1; self._raw_ts = time.time(); active = self._active_viewers
            if not active or time.monotonic() - self._last_emit < (1.0 / self.target_fps):
                continue
            if frame is None: continue
            encode_ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality])
            if encode_ok:
                with self._lock:
                    self._latest_jpeg = jpg.tobytes(); self._frame_id += 1
                self.connected = True; self._last_emit = time.monotonic()
