# Raspberry Pi IP Camera Stream (FastAPI)

This web app runs on a Raspberry Pi and serves a live multi-camera dashboard at:

- `/` for the 4-camera web page
- `/video_feed` for backward-compatible single-feed (camera 1)
- `/video_feed/{camera_id}` for per-camera MJPEG feeds (example: `/video_feed/cam2`)
- `/cameras` for camera discovery and stream status JSON
- `/health` for a simple status check

## 1. Activate your existing virtual environment

```bash
cd /home/travisopperud/ipcamera_test
source venv/bin/activate
```

## 2. Install dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

If `opencv-python-headless` fails to install on your Pi architecture, use:

```bash
sudo apt update
sudo apt install -y python3-opencv
pip install fastapi "uvicorn[standard]" python-dotenv jinja2
```

## 3. Configure camera URL

```bash
cp .env.example .env
```

Then edit `.env` and set `CAMERA_URL` to your camera stream.

For your Jovision-style camera setup, use this proven single-camera config first:

```env
CAMERA_URL=rtsp://192.168.1.127:8554/profile1
CAMERA_USERNAME=admin
CAMERA_PASSWORD=admin
RTSP_FORCE_TCP=1
RTSP_LOW_LATENCY=1
CAMERA_FALLBACKS_ENABLED=1
CAMERA_HOST=192.168.1.127
CAMERA_RTSP_PORT=8554
CAMERA_STREAM_PATHS=profile1,profile0,live0.264,live/ch00_1,Streaming/Channels/101
```

For automatic 4-camera discovery and dashboard slots, add:

```env
CAMERA_MAX_COUNT=4
CAMERA_GRID_SLOTS=4
CAMERA_SUBNET=192.168.1
CAMERA_KNOWN_HOSTS=5,16,127
CAMERA_SCAN_SUBNET=1
CAMERA_MAC_PREFIXES=e0:62:90
CAMERA_PASSWORD_CANDIDATES=admin,123456
```

Common direct-ethernet camera setups use static IPs. If needed, assign a static IP to the Pi NIC and camera so they are on the same subnet.

## 4. Run the app

```bash
source venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open:

- `http://<pi-ip>:8000/`

## 5. Validate camera connectivity with pytest

```bash
source venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
```

Tests included:

- `tests/test_camera_feed.py::test_camera_tcp_port_reachable`
- `tests/test_camera_feed.py::test_camera_produces_frames`

## Notes

- The app reconnects automatically if the camera stream drops.
- For credentials, either include them in `CAMERA_URL` or set `CAMERA_USERNAME` and `CAMERA_PASSWORD`.
- If `CAMERA_FALLBACKS_ENABLED=1` and `CAMERA_HOST` is set, the app will auto-try common Jovision RTSP paths when `CAMERA_URL` fails.
- Discovery checks known static hosts, scans the configured subnet for RTSP (`8554`), and prioritizes neighbors with MAC prefix `e0:62:90`.
- Lower `TARGET_FPS` or `JPEG_QUALITY` to reduce Pi CPU usage.

## Proven Path Log

- See `docs/PROVEN_PATH.md` for the exact working path, including dead ends and fixes.

## HEVC Warnings And Lag

If you see logs like `Could not find ref with POC` or `Duplicate POC`, the camera stream is decoding with damaged or missing reference frames (common with HEVC/H.265 under loss/jitter).

Use this order of fixes:

1. Use RTSP over TCP (`RTSP_FORCE_TCP=1`) to reduce packet-loss artifacts.
2. Use low-latency FFmpeg capture options (`RTSP_LOW_LATENCY=1`).
3. Use the camera sub-stream (`profile1`) instead of main stream (`profile0`).
4. In camera settings, prefer H.264 over H.265 when available.
5. Lower camera bitrate/fps if decode errors persist.

## Four Cameras On A Local Router (No Internet)

Recommended deployment approach:

1. Connect Pi + all cameras to a dedicated router/switch LAN.
2. Put all devices on one subnet (example `192.168.50.0/24`).
3. Reserve DHCP leases (or static IPs) so each camera keeps the same IP.
4. Use each camera sub-stream (usually lower-res/H.264) for live dashboard.
5. Run one capture worker per camera and keep only latest frame in memory per worker.
6. Serve routes like `/video_feed/cam1`, `/video_feed/cam2`, `/video_feed/cam3`, `/video_feed/cam4`.
7. Build a grid UI page to view all four streams together.

Pi sizing note:

- 4 simultaneous HEVC decodes can overwhelm smaller Pis. Use H.264 sub-streams and moderate resolution/fps for reliable low latency.

## Switch-Only Setup (No Router)

This is fully supported.

1. Connect Pi and cameras to the same unmanaged switch.
2. Assign static IPv4 on Pi `eth0` (example `192.168.50.10/24`).
3. Assign each camera static IPv4 in same subnet (example `192.168.50.101-104/24`).
4. No gateway is required for local-only streaming.

Temporary Pi setup example:

```bash
sudo ip addr flush dev eth0
sudo ip addr add 192.168.50.10/24 dev eth0
sudo ip link set eth0 up
```

## Extra Latency Tuning

New tuning option:

- `LATENCY_DROP_FRAMES=1` (default): drops queued decoded frames so stream stays close to real-time.

Recommended low-latency values in `.env`:

- `CAMERA_URL=.../profile1`
- `TARGET_FPS=15` to `25` (higher can reduce apparent delay but raises CPU)
- `JPEG_QUALITY=60` to `75`
- `RTSP_FORCE_TCP=1`
- `RTSP_LOW_LATENCY=1`
- `LATENCY_DROP_FRAMES=1` or `2`

## YOLO Readiness (No YOLO In This Repo)

Goal: make "sensor photon -> newest decodable frame in Python" as fast as possible.

Current status:

1. Capture loop now keeps the newest raw frame in memory continuously.
2. JPEG encoding is skipped when no browser viewer is connected.
3. Stale decoded frames are dropped (`LATENCY_DROP_FRAMES`) to stay near real-time.

This means processing-path latency is now optimized independently of browser streaming latency.

You can monitor freshness via `/health`:

- `processing_frame_age_ms`
- `processing_frame_id`

Residual limits are camera-side and transport-side:

1. Camera codec: prefer H.264 over H.265 for lower decode pain on Pi.
2. GOP/keyframe interval: shorter GOP reduces worst-case decode delay.
3. Camera bitrate/fps: too aggressive values increase jitter and decode artifacts.
