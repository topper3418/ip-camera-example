"""Camera discovery and RTSP URL candidate generation."""

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from urllib.parse import quote

from app.config import (
    DEFAULT_KNOWN_HOSTS,
    DEFAULT_MAC_PREFIXES,
    DEFAULT_PASSWORD_CANDIDATES,
    DEFAULT_RTSP_PORT,
    DEFAULT_STREAM_PATHS,
    build_camera_url,
    env_bool,
    env_csv,
    env_float,
    env_int,
)
from app.netutils import host_sort_key, ip_neigh_map, tcp_port_open


@dataclass
class CameraTarget:
    camera_id: str
    host: str
    mac: str | None
    stream_urls: list[str]


def _credential_pairs() -> list[tuple[str, str]]:
    username = os.getenv("CAMERA_USERNAME", "").strip() or "admin"
    passwords = []
    env_password = os.getenv("CAMERA_PASSWORD", "").strip()
    if env_password:
        passwords.append(env_password)
    for item in env_csv("CAMERA_PASSWORD_CANDIDATES", DEFAULT_PASSWORD_CANDIDATES):
        if item not in passwords:
            passwords.append(item)
    return [(username, pwd) for pwd in (passwords or ["admin"])]


def build_stream_urls_for_host(host: str) -> list[str]:
    urls: list[str] = []
    manual_url = build_camera_url()
    if manual_url and host in manual_url:
        urls.append(manual_url)
    if not env_bool("CAMERA_FALLBACKS_ENABLED", True):
        return urls
    port = env_int("CAMERA_RTSP_PORT", DEFAULT_RTSP_PORT)
    paths = [p.strip().lstrip("/") for p in env_csv("CAMERA_STREAM_PATHS", DEFAULT_STREAM_PATHS)]
    for username, password in _credential_pairs():
        user = quote(username, safe="")
        secret = quote(password, safe="")
        for path in paths:
            candidate = f"rtsp://{user}:{secret}@{host}:{port}/{path}"
            if candidate not in urls:
                urls.append(candidate)
    return urls


def discover_camera_targets(max_count: int) -> list[CameraTarget]:
    subnet = os.getenv("CAMERA_SUBNET", "192.168.1").strip()
    manual_host = os.getenv("CAMERA_HOST", "").strip()
    port = env_int("CAMERA_RTSP_PORT", DEFAULT_RTSP_PORT)
    timeout = env_float("CAMERA_SCAN_TIMEOUT_SEC", 0.2)
    hosts = {manual_host} if manual_host else set()
    for suffix in env_csv("CAMERA_KNOWN_HOSTS", DEFAULT_KNOWN_HOSTS):
        hosts.add(f"{subnet}.{int(suffix)}" if suffix.isdigit() else suffix)
    open_hosts = {host for host in hosts if host and tcp_port_open(host, port, timeout=timeout)}
    if env_bool("CAMERA_SCAN_SUBNET", True):
        scan_hosts = [f"{subnet}.{i}" for i in range(1, 255)]
        workers = max(4, env_int("CAMERA_SCAN_WORKERS", 64))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(tcp_port_open, host, port, timeout): host for host in scan_hosts}
            for future in as_completed(futures):
                if future.result():
                    open_hosts.add(futures[future])
    candidates = open_hosts or ({manual_host} if manual_host else set())
    neigh = ip_neigh_map()
    prefixes = tuple(p.lower().strip() for p in env_csv("CAMERA_MAC_PREFIXES", DEFAULT_MAC_PREFIXES))
    scored = []
    for host in candidates:
        mac = neigh.get(host, "")
        score = (40 if host in open_hosts else 0) + (20 if host.endswith(".127") else 15 if host.endswith((".16", ".5")) else 0)
        score += 50 if mac and any(mac.startswith(p) for p in prefixes) else -5 if mac else 0
        scored.append((score, host))
    scored.sort(key=lambda item: (-item[0], host_sort_key(item[1])))
    selected = scored[: max(1, max_count)]
    return [
        CameraTarget(f"cam{idx}", host, neigh.get(host), build_stream_urls_for_host(host))
        for idx, (_, host) in enumerate(selected, start=1)
    ] or ([CameraTarget("cam1", os.getenv("CAMERA_HOST", "manual"), None, [build_camera_url()])] if build_camera_url() else [])
