"""Configuration helpers and defaults."""

import os
from urllib.parse import quote

DEFAULT_RTSP_PORT = 8554
DEFAULT_STREAM_PATHS = "profile1,profile0,live0.264,live/ch00_1,Streaming/Channels/101"
DEFAULT_KNOWN_HOSTS = "5,16,127"
DEFAULT_MAC_PREFIXES = "e0:62:90"
DEFAULT_PASSWORD_CANDIDATES = "admin,123456"


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_csv(name: str, default: str) -> list[str]:
    value = os.getenv(name, default)
    return [item.strip() for item in value.split(",") if item.strip()]


def configure_opencv_capture_options() -> None:
    existing = os.getenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", "").strip()
    if existing:
        return
    options = []
    if env_bool("RTSP_FORCE_TCP", True):
        options.append("rtsp_transport;tcp")
    if env_bool("RTSP_LOW_LATENCY", True):
        options.extend(["fflags;nobuffer+discardcorrupt", "flags;low_delay"])
    if options:
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "|".join(options)


def build_camera_url() -> str:
    url = os.getenv("CAMERA_URL", "").strip()
    if not url:
        return ""
    user = os.getenv("CAMERA_USERNAME", "").strip()
    password = os.getenv("CAMERA_PASSWORD", "").strip()
    if user and password and "://" in url and "@" not in url:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://{quote(user, safe='')}:{quote(password, safe='')}@{rest}"
    return url


def sanitize_url(url: str) -> str:
    if "@" not in url or "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    auth, host = rest.rsplit("@", 1)
    if ":" not in auth:
        return f"{scheme}://***@{host}"
    user, _ = auth.split(":", 1)
    return f"{scheme}://{user}:***@{host}"
