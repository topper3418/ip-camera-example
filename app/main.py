import os
import threading
import time
from typing import Generator, Optional
from urllib.parse import quote

import cv2
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

load_dotenv()


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def configure_opencv_capture_options() -> None:
    # If the user already provided custom FFmpeg capture options, keep them.
    existing = os.getenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", "").strip()
    if existing:
        return

    options = []
    if _env_bool("RTSP_FORCE_TCP", True):
        options.append("rtsp_transport;tcp")
    if _env_bool("RTSP_LOW_LATENCY", True):
        options.extend(["fflags;nobuffer", "flags;low_delay"])

    if options:
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "|".join(options)


def build_camera_url() -> str:
    camera_url = os.getenv("CAMERA_URL", "").strip()
    if not camera_url:
        raise RuntimeError("CAMERA_URL is not set. Add it in your environment or .env file.")

    username = os.getenv("CAMERA_USERNAME", "").strip()
    password = os.getenv("CAMERA_PASSWORD", "").strip()

    if username and password and "://" in camera_url and "@" not in camera_url:
        scheme, rest = camera_url.split("://", 1)
        user = quote(username, safe="")
        secret = quote(password, safe="")
        return f"{scheme}://{user}:{secret}@{rest}"

    return camera_url


class IPCameraStream:
    def __init__(self, stream_url: str, target_fps: float, jpeg_quality: int) -> None:
        self.stream_url = stream_url
        self.target_fps = max(1.0, target_fps)
        self.jpeg_quality = max(20, min(95, jpeg_quality))
        self._frame_interval = 1.0 / self.target_fps

        self._capture: Optional[cv2.VideoCapture] = None
        self._latest_jpeg: Optional[bytes] = None
        self._lock = threading.Lock()
        self._running = False
        self._reader_thread: Optional[threading.Thread] = None
        self.connected = False
        self._last_emit = 0.0
        self._latest_frame_id = 0
        self._latency_drop_frames = max(0, _env_int("LATENCY_DROP_FRAMES", 1))
        self._latest_raw_frame = None
        self._latest_raw_frame_id = 0
        self._latest_raw_timestamp = 0.0
        self._active_viewers = 0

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

    def get_frame(self) -> tuple[Optional[bytes], int]:
        with self._lock:
            return self._latest_jpeg, self._latest_frame_id

    def get_processing_frame(self):
        with self._lock:
            return self._latest_raw_frame, self._latest_raw_frame_id, self._latest_raw_timestamp

    def register_viewer(self) -> None:
        with self._lock:
            self._active_viewers += 1

    def unregister_viewer(self) -> None:
        with self._lock:
            self._active_viewers = max(0, self._active_viewers - 1)

    def has_active_viewers(self) -> bool:
        with self._lock:
            return self._active_viewers > 0

    def _open_capture(self) -> bool:
        self._release_capture()
        cap = cv2.VideoCapture(self.stream_url, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(self.stream_url)

        if not cap.isOpened():
            self.connected = False
            self._release_capture()
            return False

        # Keep only the most recent frame to avoid multi-second queue buildup.
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if hasattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC"):
            cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000)
        if hasattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC"):
            cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)

        self._capture = cap
        self.connected = True
        return True

    def _release_capture(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None

    def _reader_loop(self) -> None:
        while self._running:
            if self._capture is None and not self._open_capture():
                time.sleep(1.0)
                continue

            if self._capture is None:
                time.sleep(1.0)
                continue

            ok, frame = self._capture.read()
            if not ok:
                self.connected = False
                self._release_capture()
                time.sleep(0.5)
                continue

            # Drop one or more queued frames and encode the newest available frame.
            # This helps keep end-to-end latency low when decode or network jitter occurs.
            if self._latency_drop_frames > 0:
                for _ in range(self._latency_drop_frames):
                    if not self._capture.grab():
                        break
                latest_ok, latest_frame = self._capture.retrieve()
                if latest_ok and latest_frame is not None:
                    frame = latest_frame

            # Keep the newest decoded frame available for processing (YOLO path).
            with self._lock:
                self._latest_raw_frame = frame
                self._latest_raw_frame_id += 1
                self._latest_raw_timestamp = time.time()

            # Skip JPEG work if no browser clients are connected.
            if not self.has_active_viewers():
                continue

            now = time.monotonic()
            if now - self._last_emit < self._frame_interval:
                continue

            encode_ok, jpg = cv2.imencode(
                ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality]
            )
            if encode_ok:
                with self._lock:
                    self._latest_jpeg = jpg.tobytes()
                    self._latest_frame_id += 1
                self.connected = True
                self._last_emit = now


def frame_generator(camera: IPCameraStream) -> Generator[bytes, None, None]:
    last_frame_id = -1
    camera.register_viewer()
    try:
        while True:
            frame, frame_id = camera.get_frame()
            if frame is None or frame_id == last_frame_id:
                time.sleep(0.005)
                continue

            last_frame_id = frame_id

            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
    finally:
        camera.unregister_viewer()


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
app = FastAPI(title="Pi IP Camera Stream")

camera_stream: Optional[IPCameraStream] = None


@app.on_event("startup")
def startup_event() -> None:
    global camera_stream
    configure_opencv_capture_options()
    stream_url = build_camera_url()
    target_fps = _env_float("TARGET_FPS", 15.0)
    jpeg_quality = _env_int("JPEG_QUALITY", 80)

    camera_stream = IPCameraStream(
        stream_url=stream_url,
        target_fps=target_fps,
        jpeg_quality=jpeg_quality,
    )
    camera_stream.start()


@app.on_event("shutdown")
def shutdown_event() -> None:
    if camera_stream:
        camera_stream.stop()


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/video_feed")
def video_feed() -> StreamingResponse:
    if camera_stream is None:
        return StreamingResponse(content=iter(()), media_type="text/plain")
    return StreamingResponse(
        frame_generator(camera_stream),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/health")
def health() -> JSONResponse:
    processing_age_ms = None
    raw_frame_id = 0
    if camera_stream:
        _, raw_frame_id, raw_ts = camera_stream.get_processing_frame()
        if raw_ts > 0:
            processing_age_ms = round((time.time() - raw_ts) * 1000.0, 2)

    return JSONResponse(
        {
            "status": "ok",
            "camera_connected": bool(camera_stream and camera_stream.connected),
            "processing_frame_age_ms": processing_age_ms,
            "processing_frame_id": raw_frame_id,
        }
    )
