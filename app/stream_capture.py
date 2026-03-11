"""Capture-open helpers for RTSP camera workers."""

import cv2

from app.config import DEFAULT_RTSP_PORT, env_int, sanitize_url
from app.netutils import extract_host_port, tcp_port_open


def try_open_capture(stream_urls: list[str]) -> tuple[cv2.VideoCapture | None, str | None, str | None]:
    """Try URL candidates and return (capture, selected_url, error)."""
    for candidate in stream_urls:
        host, port = extract_host_port(candidate, env_int("CAMERA_RTSP_PORT", DEFAULT_RTSP_PORT))
        if host and not tcp_port_open(host, port, timeout=0.35):
            return None, None, f"RTSP endpoint unreachable ({host}:{port})"

        cap = cv2.VideoCapture(candidate, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(candidate)
        if not cap.isOpened():
            cap.release()
            continue

        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        ok, frame = cap.read()
        if ok and frame is not None:
            print(f"[camera] Connected to {sanitize_url(candidate)}")
            return cap, candidate, None
        cap.release()

    return None, None, "No stream candidate produced decodable frames"
