import os
import socket
import time
from urllib.parse import urlparse
from urllib.parse import quote

import cv2
from dotenv import load_dotenv

load_dotenv()


def _camera_url() -> str:
    url = os.getenv("CAMERA_URL", "").strip()
    assert url, "CAMERA_URL is not set. Configure it in .env before running tests."

    username = os.getenv("CAMERA_USERNAME", "").strip()
    password = os.getenv("CAMERA_PASSWORD", "").strip()

    if username and password and "://" in url and "@" not in url:
        scheme, rest = url.split("://", 1)
        user = quote(username, safe="")
        secret = quote(password, safe="")
        return f"{scheme}://{user}:{secret}@{rest}"

    return url


def _camera_host_port(url: str) -> tuple[str, int]:
    parsed = urlparse(url)
    assert parsed.hostname, f"Unable to parse hostname from CAMERA_URL: {url}"

    if parsed.port is not None:
        return parsed.hostname, parsed.port

    default_ports = {
        "rtsp": 554,
        "http": 80,
        "https": 443,
    }
    port = default_ports.get(parsed.scheme.lower(), 554)
    return parsed.hostname, port


def test_camera_tcp_port_reachable() -> None:
    url = _camera_url()
    host, port = _camera_host_port(url)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        result = sock.connect_ex((host, port))

    assert result == 0, (
        f"Camera endpoint {host}:{port} is not reachable from this Pi. "
        "Check ethernet IP/subnet config and camera power/link."
    )


def test_camera_produces_frames() -> None:
    url = _camera_url()

    cap = cv2.VideoCapture(url)
    try:
        assert cap.isOpened(), (
            "OpenCV could not open CAMERA_URL. Verify credentials/path/protocol."
        )

        deadline = time.time() + 15
        frame_received = False

        while time.time() < deadline:
            ok, frame = cap.read()
            if ok and frame is not None and getattr(frame, "size", 0) > 0:
                frame_received = True
                break
            time.sleep(0.2)

        assert frame_received, (
            "Connected to camera but no frames were read within 15 seconds."
        )
    finally:
        cap.release()
