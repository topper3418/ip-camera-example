"""Application state and view-model helpers."""

import os

from app.config import env_int
from app.discovery import CameraTarget
from app.netutils import interface_state
from app.streams import IPCameraStream

camera_streams: dict[str, IPCameraStream] = {}
camera_targets: dict[str, CameraTarget] = {}


def network_status() -> dict:
    iface = os.getenv("CAMERA_INTERFACE", "eth0").strip() or "eth0"
    state = interface_state(iface)
    return {
        "interface": iface,
        "state": state,
        "link_ready": state == "UP",
        "message": f"{iface} link is up." if state == "UP" else f"{iface} link is {state}.",
    }


def camera_slots() -> list[dict]:
    slots = max(1, env_int("CAMERA_GRID_SLOTS", 4))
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


def reset_state() -> None:
    for stream in camera_streams.values():
        stream.stop()
    camera_streams.clear()
    camera_targets.clear()
