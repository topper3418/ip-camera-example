"""Network utility helpers."""

import socket
import subprocess
from urllib.parse import urlparse


def host_sort_key(host: str) -> tuple[int, int, int, int]:
    parts = host.split(".")
    if len(parts) != 4:
        return (999, 999, 999, 999)
    try:
        return tuple(int(p) for p in parts)  # type: ignore[return-value]
    except ValueError:
        return (999, 999, 999, 999)


def tcp_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def ip_neigh_map() -> dict[str, str]:
    try:
        result = subprocess.run(
            ["ip", "neigh", "show"], capture_output=True, text=True, check=False
        )
    except Exception:
        return {}
    mapping: dict[str, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5 or "lladdr" not in parts:
            continue
        idx = parts.index("lladdr")
        if idx + 1 < len(parts):
            mapping[parts[0]] = parts[idx + 1].lower()
    return mapping


def interface_state(interface: str) -> str:
    try:
        result = subprocess.run(
            ["ip", "-brief", "link", "show", interface],
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception:
        return "unknown"
    line = result.stdout.strip()
    parts = line.split()
    return parts[1].upper() if len(parts) >= 2 else "unknown"


def extract_host_port(url: str, default_port: int) -> tuple[str | None, int]:
    try:
        parsed = urlparse(url)
    except Exception:
        return None, default_port
    if not parsed.hostname:
        return None, default_port
    return parsed.hostname, parsed.port or default_port
