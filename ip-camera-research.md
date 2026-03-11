# IP Camera Research - Cheap Chinese PoE Cameras (Jovision OEM/Rebrands)

- **Date:** ~March 2026
- **Setup:** Raspberry Pi (headless, Linux) connected to unmanaged switch with 4 PoE cameras
- **Goal:** Detect cameras on local segment, access streams (RTSP), no full network integration yet
- **Hardware Insight:** Cameras appear to be Jovision Science & Technology Co., Ltd. products (MAC prefix `e0:62:90:xx:xx:xx`)

## Key Findings

### Camera Defaults (Typical for these cheap models)

- **Static IPs (factory-set, no DHCP request):**
  - `192.168.1.5`
  - `192.168.1.16`
  - `192.168.1.127`
  - (likely one more in `192.168.1.x` range)

- **Default Credentials:**
  - Username: `admin`
  - Password: `admin` or `123456` (both seen in documentation; `admin` worked for RTSP)

- **Web UI:**
  - Port `80`
  - Login page uses client-side MD5 hashing (`md5Encrypt.js`), multiple languages (`zh/en/de`)
  - Endpoint likely `/cgi-bin/...` (not directly on `/index.html`)

- **RTSP Stream:**
  - Port: `8554` (non-standard; `554` may not work)
  - Working URL (sub-stream, 720x480 HEVC, 12.5 fps):
    - `rtsp://admin:admin@192.168.1.127:8554/profile1`
  - Possible main stream paths (higher res, test these):
    - `rtsp://admin:admin@192.168.1.xxx:8554/live0.264`
    - `rtsp://admin:admin@192.168.1.xxx:8554/live/ch00_1`
    - `rtsp://admin:admin@192.168.1.xxx:8554/Streaming/Channels/101`
  - Transport: TCP interleaved required (`-rtsp_transport tcp` in ffmpeg) — UDP often fails with `461 Unsupported Transport`
  - Audio: G.711 mu-law, 8 kHz mono

## Detection Method (Unmanaged Switch, No DHCP)

### Passive sniffing with `tcpdump` (best for noisy boot behavior)

```bash
sudo tcpdump -i eth0 -nn -e arp
```

- Look for source MACs starting with `e0:62:90:`
- `tell` field shows self-claimed static IP
- Cameras constantly ARP-request `who-has 192.168.1.1` (gateway probe)

### Active scanning (alternative / cleaner list)

```bash
sudo apt install arp-scan
sudo arp-scan --localnet
```

Set Pi on same subnet (temporary):

```bash
sudo ip addr flush dev eth0
sudo ip addr add 192.168.1.50/24 dev eth0
sudo ip link set eth0 up
```

## Verification and Streaming Commands

Probe stream metadata:

```bash
ffprobe -v error -show_format -show_streams -rtsp_transport tcp rtsp://admin:admin@192.168.1.127:8554/profile1
```

Play live (console stats or X-forwarded window):

```bash
ffplay -rtsp_transport tcp rtsp://admin:admin@192.168.1.127:8554/profile1
```

Capture snapshot:

```bash
ffmpeg -rtsp_transport tcp -i rtsp://admin:admin@192.168.1.127:8554/profile1 -vframes 1 snapshot.jpg
```

## Python / OpenCV Snippet (Basic Capture)

```python
import cv2
import os

os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
url = "rtsp://admin:admin@192.168.1.127:8554/profile1"

cap = cv2.VideoCapture(url)
if not cap.isOpened():
    print("Failed to open stream")
else:
    print("Stream opened")

while True:
    ret, frame = cap.read()
    if ret:
        cv2.imshow("Camera", frame)
        if cv2.waitKey(1) & 0xFF == ord('q'):
            break
    else:
        break

cap.release()
cv2.destroyAllWindows()
```

## Recommendations / Next Steps

- Isolate one camera at a time (unplug others) to reduce noise
- Factory reset if password changed or RTSP fails (pinhole button, hold 10-30 s)
- Once confirmed, access web UI and change to DHCP or desired static IP
- Enable ONVIF if needed for discovery later
- Document per-camera MAC -> IP -> stream URL mapping

## Bottom Line

These cameras are very chatty on ARP at boot, easy to detect without DHCP, and stream reliably over RTSP/TCP with known creds. No fancy server needed for initial access.
