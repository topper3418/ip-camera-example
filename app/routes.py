"""FastAPI route registration."""

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from app.state import camera_slots, camera_streams, camera_targets, network_status
from app.streams import frame_generator


def register_routes(app: FastAPI, templates: Jinja2Templates) -> None:
    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse("index.html", {"request": request, "camera_slots": camera_slots()})

    @app.get("/video_feed")
    def video_feed() -> StreamingResponse:
        if not camera_streams:
            return StreamingResponse(content=iter(()), media_type="text/plain")
        first = camera_streams.get("cam1") or next(iter(camera_streams.values()))
        return StreamingResponse(
            frame_generator(first),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/video_feed/{camera_id}")
    def video_feed_camera(camera_id: str):
        camera = camera_streams.get(camera_id)
        if camera is None:
            return JSONResponse({"error": "camera not found", "camera_id": camera_id}, status_code=404)
        return StreamingResponse(
            frame_generator(camera),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/cameras")
    def cameras() -> JSONResponse:
        details = []
        for slot in camera_slots():
            stream = camera_streams.get(slot["camera_id"])
            target = camera_targets.get(slot["camera_id"])
            status = stream.status() if stream else {"connected": False, "processing_frame_id": 0, "processing_frame_age_ms": None, "selected_url": None, "error": None}
            details.append({**slot, **status, "mac": target.mac if target else None})
        return JSONResponse({"network": network_status(), "cameras": details})

    @app.get("/health")
    def health() -> JSONResponse:
        connected = 0
        cameras = []
        for camera_id, stream in camera_streams.items():
            status = stream.status()
            if status["connected"]:
                connected += 1
            target = camera_targets.get(camera_id)
            cameras.append({"camera_id": camera_id, "host": target.host if target else None, "mac": target.mac if target else None, **status})
        return JSONResponse({"status": "ok", "network": network_status(), "camera_count": len(camera_streams), "connected_count": connected, "cameras": cameras})
