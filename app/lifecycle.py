"""Startup and shutdown lifecycle hooks."""

from app.config import configure_opencv_capture_options, env_float, env_int
from app.discovery import discover_camera_targets
from app.state import camera_streams, camera_targets, network_status, reset_state
from app.streams import IPCameraStream


def startup() -> None:
    configure_opencv_capture_options()
    net = network_status()
    if not net["link_ready"]:
        print(f"[camera] {net['message']} camera streams will stay offline until link is restored")
    max_count = max(1, env_int("CAMERA_MAX_COUNT", 4))
    target_fps = env_float("TARGET_FPS", 15.0)
    jpeg_quality = env_int("JPEG_QUALITY", 80)
    for target in discover_camera_targets(max_count=max_count):
        stream = IPCameraStream(target.stream_urls, target_fps, jpeg_quality)
        stream.start()
        camera_targets[target.camera_id] = target
        camera_streams[target.camera_id] = stream


def shutdown() -> None:
    reset_state()
