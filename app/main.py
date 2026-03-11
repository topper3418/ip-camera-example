import os
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Generator, Optional
from urllib.parse import urlparse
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


def _env_csv(name: str, default: str) -> list[str]:
    value = os.getenv(name, default)
    return [item.strip() for item in value.split(",") if item.strip()]


def configure_opencv_capture_options() -> None:
    # If the user already provided custom FFmpeg capture options, keep them.
    existing = os.getenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", "").strip()
    if existing:
        return

    options = []
    if _env_bool("RTSP_FORCE_TCP", True):
        options.append("rtsp_transport;tcp")
    if _env_bool("RTSP_LOW_LATENCY", True):
        options.extend(["fflags;nobuffer+discardcorrupt", "flags;low_delay"])

    if options:
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "|".join(options)


def build_camera_url() -> str:
    camera_url = os.getenv("CAMERA_URL", "").strip()
    if not camera_url:
        return ""

    username = os.getenv("CAMERA_USERNAME", "").strip()
    password = os.getenv("CAMERA_PASSWORD", "").strip()

    if username and password and "://" in camera_url and "@" not in camera_url:
        scheme, rest = camera_url.split("://", 1)
        user = quote(username, safe="")
        secret = quote(password, safe="")
        return f"{scheme}://{user}:{secret}@{rest}"

    return camera_url


def _sanitize_url(url: str) -> str:
    if "@" not in url or "://" not in url:
        return url

    scheme, rest = url.split("://", 1)
    auth, host = rest.rsplit("@", 1)
    if ":" not in auth:
        return f"{scheme}://***@{host}"

    user, _ = auth.split(":", 1)
    return f"{scheme}://{user}:***@{host}"


def _host_sort_key(host: str) -> tuple[int, int, int, int]:
    parts = host.split(".")
    if len(parts) != 4:
        return (999, 999, 999, 999)
    try:
        return tuple(int(p) for p in parts)  # type: ignore[return-value]
    except ValueError:
        return (999, 999, 999, 999)


def _tcp_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def _ip_neigh_map() -> dict[str, str]:
    try:
        result = subprocess.run(
            ["ip", "neigh", "show"],
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception:
        return {}

    mapping: dict[str, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        host = parts[0]
        if "lladdr" not in parts:
            continue
        idx = parts.index("lladdr")
        if idx + 1 >= len(parts):
            continue
        mapping[host] = parts[idx + 1].lower()
    return mapping


def _credential_pairs() -> list[tuple[str, str]]:
    username = os.getenv("CAMERA_USERNAME", "").strip() or "admin"
    default_passwords = _env_csv("CAMERA_PASSWORD_CANDIDATES", "admin,123456")
    env_password = os.getenv("CAMERA_PASSWORD", "").strip()

    passwords: list[str] = []
    if env_password:
        passwords.append(env_password)
    for item in default_passwords:
        if item not in passwords:
            passwords.append(item)

    if not passwords:
        passwords = ["admin"]

    return [(username, password) for password in passwords]


def build_stream_urls_for_host(host: str) -> list[str]:
    paths = [
        path.strip().lstrip("/")
        for path in _env_csv(
            "CAMERA_STREAM_PATHS",
            "profile1,profile0,live0.264,live/ch00_1,Streaming/Channels/101",
        )
    ]
    port = _env_int("CAMERA_RTSP_PORT", 8554)

    urls: list[str] = []

    manual_url = build_camera_url()
    if manual_url and host in manual_url:
        urls.append(manual_url)

    for username, password in _credential_pairs():
        user = quote(username, safe="")
        secret = quote(password, safe="")
        for path in paths:
            candidate = f"rtsp://{user}:{secret}@{host}:{port}/{path}"
            if candidate not in urls:
                urls.append(candidate)

    return urls


@dataclass
class CameraTarget:
    camera_id: str
    host: str
    mac: Optional[str]
    stream_urls: list[str]


def _interface_state(interface: str) -> str:
    try:
        result = subprocess.run(
            ["ip", "-brief", "link", "show", interface],
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception:
        return "unknown"

    line = result.stdout.strip()
    if not line:
        return "unknown"
    parts = line.split()
    if len(parts) < 2:
        return "unknown"
    return parts[1].upper()


def _extract_host_port(url: str, default_port: int = 8554) -> tuple[Optional[str], int]:
    try:
        parsed = urlparse(url)
    except Exception:
        return None, default_port
    if not parsed.hostname:
        return None, default_port
    return parsed.hostname, parsed.port or default_port


def discover_camera_targets(max_count: int) -> list[CameraTarget]:
    subnet = os.getenv("CAMERA_SUBNET", "192.168.1").strip()
    known_hosts = _env_csv("CAMERA_KNOWN_HOSTS", "5,16,127")
    manual_host = os.getenv("CAMERA_HOST", "").strip()
    port = _env_int("CAMERA_RTSP_PORT", 8554)
    scan_subnet = _env_bool("CAMERA_SCAN_SUBNET", True)
    scan_timeout = _env_float("CAMERA_SCAN_TIMEOUT_SEC", 0.2)
    scan_workers = _env_int("CAMERA_SCAN_WORKERS", 64)
    mac_prefixes = tuple(
        prefix.lower().strip()
        for prefix in _env_csv("CAMERA_MAC_PREFIXES", "e0:62:90")
    )

    candidate_hosts: set[str] = set()
    if manual_host:
        candidate_hosts.add(manual_host)
    for suffix in known_hosts:
        if suffix.isdigit():
            candidate_hosts.add(f"{subnet}.{int(suffix)}")
        elif "." in suffix:
            candidate_hosts.add(suffix)

    open_rtsp_hosts: set[str] = set()

    # Probe known candidates first to avoid showing fake "detected" cameras.
    for host in list(candidate_hosts):
        if _tcp_port_open(host, port, timeout=scan_timeout):
            open_rtsp_hosts.add(host)

    if scan_subnet:
        scan_hosts = [f"{subnet}.{i}" for i in range(1, 255)]
        with ThreadPoolExecutor(max_workers=max(4, scan_workers)) as pool:
            futures = {
                pool.submit(_tcp_port_open, host, port, scan_timeout): host
                for host in scan_hosts
            }
            for future in as_completed(futures):
                host = futures[future]
                try:
                    if future.result():
                        open_rtsp_hosts.add(host)
                except Exception:
                    continue

    if open_rtsp_hosts:
        candidate_hosts = set(open_rtsp_hosts)
    else:
        # Keep manual host as a fallback candidate only when nothing is reachable.
        candidate_hosts = {manual_host} if manual_host else set()

    neigh = _ip_neigh_map()
    scored_hosts: list[tuple[int, str]] = []
    for host in candidate_hosts:
        score = 0
        if host in open_rtsp_hosts:
            score += 40
        if host.endswith(".127"):
            score += 20
        elif host.endswith(".16") or host.endswith(".5"):
            score += 15

        mac = neigh.get(host, "")
        if mac and any(mac.startswith(prefix) for prefix in mac_prefixes):
            score += 50
        elif mac:
            score -= 5

        scored_hosts.append((score, host))

    scored_hosts.sort(key=lambda item: (-item[0], _host_sort_key(item[1])))
    selected = scored_hosts[: max(1, max_count)]

    targets: list[CameraTarget] = []
    for idx, (_, host) in enumerate(selected, start=1):
        targets.append(
            CameraTarget(
                camera_id=f"cam{idx}",
                host=host,
                mac=neigh.get(host),
                stream_urls=build_stream_urls_for_host(host),
            )
        )

    if not targets:
        manual_url = build_camera_url()
        if manual_url:
            targets.append(
                CameraTarget(
                    camera_id="cam1",
                    host=os.getenv("CAMERA_HOST", "manual"),
                    mac=None,
                    stream_urls=[manual_url],
                )
            )

    return targets


def build_camera_url_candidates() -> list[str]:
    primary = build_camera_url()
    candidates: list[str] = [primary]

    # Optional fallback list for Jovision-style cameras with non-standard RTSP port/paths.
    fallback_enabled = _env_bool("CAMERA_FALLBACKS_ENABLED", True)
    if not fallback_enabled:
        return candidates

    username = os.getenv("CAMERA_USERNAME", "").strip() or "admin"
    password = os.getenv("CAMERA_PASSWORD", "").strip() or "admin"
    host = os.getenv("CAMERA_HOST", "").strip()
    port = _env_int("CAMERA_RTSP_PORT", 8554)

    if not host:
        return candidates

    stream_paths = [
        path.strip().lstrip("/")
        for path in os.getenv(
            "CAMERA_STREAM_PATHS",
            "profile1,profile0,live0.264,live/ch00_1,Streaming/Channels/101",
        ).split(",")
        if path.strip()
    ]

    user = quote(username, safe="")
    secret = quote(password, safe="")

    for path in stream_paths:
        url = f"rtsp://{user}:{secret}@{host}:{port}/{path}"
        if url not in candidates:
            candidates.append(url)

    return candidates


class IPCameraStream:
    def __init__(self, stream_urls: list[str], target_fps: float, jpeg_quality: int) -> None:
        self.stream_urls = [u for u in stream_urls if u.strip()]
        if not self.stream_urls:
            raise ValueError("At least one stream URL is required")
        self.stream_url = self.stream_urls[0]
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
        self._selected_url: Optional[str] = None
        self._last_error: Optional[str] = None
        self._next_retry_time = 0.0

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

    def status(self) -> dict:
        with self._lock:
            age_ms = None
            if self._latest_raw_timestamp > 0:
                age_ms = round((time.time() - self._latest_raw_timestamp) * 1000.0, 2)
            return {
                "connected": self.connected,
                "processing_frame_id": self._latest_raw_frame_id,
                "processing_frame_age_ms": age_ms,
                "selected_url": _sanitize_url(self._selected_url or self.stream_url),
                "error": self._last_error,
            }

    def _open_capture(self) -> bool:
        self._release_capture()

        for candidate in self.stream_urls:
            host, port = _extract_host_port(candidate, default_port=_env_int("CAMERA_RTSP_PORT", 8554))
            if host is not None and not _tcp_port_open(host, port, timeout=0.35):
                self._last_error = f"RTSP endpoint unreachable ({host}:{port})"
                continue

            cap = cv2.VideoCapture(candidate, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(candidate)

            if not cap.isOpened():
                cap.release()
                continue

            # Keep only the most recent frame to avoid multi-second queue buildup.
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if hasattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC"):
                cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000)
            if hasattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC"):
                cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)

            ok, frame = cap.read()
            if ok and frame is not None:
                self._capture = cap
                self.connected = True
                self._selected_url = candidate
                self._last_error = None
                print(f"[camera] Connected to {_sanitize_url(candidate)}")
                return True

            cap.release()

        self.connected = False
        self._release_capture()
        return False

    def _release_capture(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None

    def _reader_loop(self) -> None:
        while self._running:
            if time.monotonic() < self._next_retry_time:
                time.sleep(0.2)
                continue

            if self._capture is None and not self._open_capture():
                self._next_retry_time = time.monotonic() + max(1.0, _env_float("CAMERA_RETRY_DELAY_SEC", 4.0))
                time.sleep(0.2)
                continue

            if self._capture is None:
                time.sleep(1.0)
                continue

            ok, frame = self._capture.read()
            if not ok:
                self.connected = False
                 
                self._last_error = "Stream read failed; reconnecting"
                self._release_capture()
                self._next_retry_time = time.monotonic() + max(1.0, _env_float("CAMERA_RETRY_DELAY_SEC", 4.0))
                time.sleep(0.2)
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

camera_streams: dict[str, IPCameraStream] = {}
camera_targets: dict[str, CameraTarget] = {}


def _network_status() -> dict:
    iface = os.getenv("CAMERA_INTERFACE", "eth0").strip() or "eth0"
    state = _interface_state(iface)
    return {
        "interface": iface,
        "state": state,
        "link_ready": state == "UP",
        "message": (
            f"{iface} link is {state}."
            if state != "UP"
            else f"{iface} link is up."
        ),
    }


def _camera_slots() -> list[dict]:
    slots = max(1, _env_int("CAMERA_GRID_SLOTS", 4))
    output: list[dict] = []
    for index in range(1, slots + 1):
        camera_id = f"cam{index}"
        stream = camera_streams.get(camera_id)
        target = camera_targets.get(camera_id)
        output.append(
            {
                "camera_id": camera_id,
                "label": f"Camera {index}",
                "host": target.host if target else "Not detected",
                "detected": stream is not None,
                "connected": bool(stream and stream.connected),
                "stream_path": f"/video_feed/{camera_id}" if stream else "",
                "error": stream.status().get("error") if stream else None,
            }
        )
    return output


@app.on_event("startup")
def startup_event() -> None:
    configure_opencv_capture_options()
    net = _network_status()
    if not net["link_ready"]:
        print(f"[camera] {net['message']} camera streams will stay offline until link is restored")

    max_count = max(1, _env_int("CAMERA_MAX_COUNT", 4))
    targets = discover_camera_targets(max_count=max_count)
    target_fps = _env_float("TARGET_FPS", 15.0)
    jpeg_quality = _env_int("JPEG_QUALITY", 80)

    for target in targets:
        stream = IPCameraStream(
            stream_urls=target.stream_urls,
            target_fps=target_fps,
            jpeg_quality=jpeg_quality,
        )
        stream.start()
        camera_targets[target.camera_id] = target
        camera_streams[target.camera_id] = stream


@app.on_event("shutdown")
def shutdown_event() -> None:
    for stream in camera_streams.values():
        stream.stop()
    camera_streams.clear()
    camera_targets.clear()


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "camera_slots": _camera_slots(),
        },
    )


@app.get("/video_feed")
def video_feed() -> StreamingResponse:
    if not camera_streams:
        return StreamingResponse(content=iter(()), media_type="text/plain")

    first_camera = camera_streams.get("cam1") or next(iter(camera_streams.values()))
    return StreamingResponse(
        frame_generator(first_camera),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/video_feed/{camera_id}")
def video_feed_camera(camera_id: str):
    camera = camera_streams.get(camera_id)
    if camera is None:
        return JSONResponse({"error": "camera not found", "camera_id": camera_id}, status_code=404)

    return StreamingResponse(
        frame_generator(camera),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/cameras")
def cameras() -> JSONResponse:
    details = []
    for slot in _camera_slots():
        stream = camera_streams.get(slot["camera_id"])
        target = camera_targets.get(slot["camera_id"])
        status = stream.status() if stream else {
            "connected": False,
            "processing_frame_id": 0,
            "processing_frame_age_ms": None,
            "selected_url": None,
            "error": None,
        }
        details.append(
            {
                **slot,
                **status,
                "mac": target.mac if target else None,
            }
        )

    return JSONResponse({"network": _network_status(), "cameras": details})


@app.get("/health")
def health() -> JSONResponse:
    connected = 0
    cameras = []
    for camera_id, stream in camera_streams.items():
        status = stream.status()
        if status["connected"]:
            connected += 1
        target = camera_targets.get(camera_id)
        cameras.append(
            {
                "camera_id": camera_id,
                "host": target.host if target else None,
                "mac": target.mac if target else None,
                **status,
            }
        )

    return JSONResponse(
        {
            "status": "ok",
            "network": _network_status(),
            "camera_count": len(camera_streams),
            "connected_count": connected,
            "cameras": cameras,
        }
    )
