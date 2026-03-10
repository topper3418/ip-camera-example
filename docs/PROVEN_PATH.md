# Proven Path Log (Raspberry Pi + Direct IP Camera)

This is the exact path that worked, including dead ends and corrections.

## Dead Ends We Hit

1. Started with sample URL (`rtsp://192.168.10.2:554/stream1`) from `.env.example`.
- Result: timeouts and no stream.
- Why: it was placeholder data, not your camera endpoint.

2. `eth0` had no IPv4 address.
- Result: no reachability to camera targets.
- Why: direct cable link needs subnet assignment or DHCP response.

3. Temporary DHCP on `eth0` gave IPv4LL (`169.254.x.x`) but no camera found in local scan.
- Result: still no frames.
- Why: camera was using another subnet.

## Correct Path That Worked

1. Verified physical link:
- `eth0` state `UP` and carrier `1`.

2. Probed likely direct-link camera subnets:
- Temporarily assigned `eth0` to common `/24` ranges.
- Scanned camera ports (`80`, `554`, `8554`, `8080`).

3. Found camera candidate:
- Host: `192.168.1.127`
- Open ports: `80`, `8554`

4. Fingerprinted camera web UI:
- Vendor JS exposed `/cgi-bin/jvsweb.cgi` with `get_stream_url` API.
- Discovered stream paths:
  - `rtsp://192.168.1.127:8554/profile0`
  - `rtsp://192.168.1.127:8554/profile1`

5. Confirmed authentication and frames:
- RTSP required auth (`401` without creds).
- Valid stream with `admin` user and configured password.
- OpenCV frame read succeeded.

6. Set working app config:
- `CAMERA_URL=rtsp://192.168.1.127:8554/profile1`
- `CAMERA_USERNAME=admin`
- `CAMERA_PASSWORD=admin`
- `RTSP_FORCE_TCP=1`
- `RTSP_LOW_LATENCY=1`

7. Verified tests:
- `tests/test_camera_feed.py` passed after fixing test URL builder to include optional username/password from `.env`.

8. Confirmed switch-only viability (no router):
- Direct camera LAN works through a plain switch when all devices are static IPs in the same subnet.

## Why Lag Happened

The reader loop previously slept each cycle, allowing capture buffering to grow. That can create multi-second delay on live streams.

## Latency Fixes Applied

1. Forced RTSP-over-TCP by default for reliability.
2. Set low-latency FFmpeg capture options when not overridden.
3. Set capture buffer size to `1` when supported.
4. Removed per-frame sleep in capture loop and only throttled JPEG emit rate.
5. Recommended `profile1` (faster first frame on this setup).
6. Added `LATENCY_DROP_FRAMES` queue-trimming to prefer newest frame over stale buffered frames.
7. Prioritized processing path: keep newest raw decoded frame in memory and skip JPEG encode work when no web viewer is active.
