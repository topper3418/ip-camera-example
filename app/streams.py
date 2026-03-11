"""MJPEG response generator and worker re-export."""

import time
from typing import Generator

from app.stream_worker import IPCameraStream


def frame_generator(camera: IPCameraStream) -> Generator[bytes, None, None]:
    """Yield MJPEG multipart bytes from the latest encoded frame."""
    last_id = -1
    camera.register_viewer()
    try:
        while True:
            frame, frame_id = camera.get_frame()
            if frame is None or frame_id == last_id:
                time.sleep(0.005)
                continue
            last_id = frame_id
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
    finally:
        camera.unregister_viewer()
