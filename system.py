"""
Decoupled module: system
Extracted from cli.py
"""
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError as exc:
        logger.debug("Could not determine local IP: %s", exc)
        return "127.0.0.1"


class SleepInhibitor:
    """Inhibits system sleep, idle timeout, and lid-close suspend while server is active."""
    def __init__(self, reason: str = "Streaming anime to mobile device"):
        self.reason = reason
        self._proc: Optional[subprocess.Popen] = None

    def build_command(self) -> list[str]:
        has_systemd = bool(shutil.which("systemd-inhibit"))
        has_gnome = bool(shutil.which("gnome-session-inhibit"))

        if has_systemd and has_gnome:
            return [
                "systemd-inhibit",
                "--what=sleep:idle:handle-lid-switch",
                "--who=anime-cli",
                f"--why={self.reason}",
                "gnome-session-inhibit",
                "--inhibit", "suspend:idle",
                "--app-id", "anime-cli",
                "--reason", self.reason,
                "sleep", "infinity"
            ]
        elif has_gnome:
            return [
                "gnome-session-inhibit",
                "--inhibit", "suspend:idle",
                "--app-id", "anime-cli",
                "--reason", self.reason,
                "sleep", "infinity"
            ]
        elif has_systemd:
            return [
                "systemd-inhibit",
                "--what=sleep:idle:handle-lid-switch",
                "--who=anime-cli",
                f"--why={self.reason}",
                "sleep", "infinity"
            ]
        return ["sleep", "infinity"]

    def start(self):
        cmd = self.build_command()
        if len(cmd) <= 2:
            return
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            logger.warning("Failed to start SleepInhibitor: %s", exc)

    def stop(self):
        if not self._proc:
            return
        try:
            self._proc.terminate()
            self._proc.wait(timeout=1.0)
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("SleepInhibitor stop error: %s", exc)
        finally:
            self._proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()


def _read_tunnel_log_url(log_path: str, current_url: Optional[str]) -> tuple[Optional[str], bool]:
    if not os.path.exists(log_path):
        return current_url, False
    try:
        with open(log_path, "r", errors="ignore") as f:
            content = f.read()
        if not current_url:
            m = re.search(r"https://[a-zA-Z0-9\-]+\.trycloudflare\.com", content)
            if m:
                current_url = m.group(0)
        ready = bool(current_url and "Registered tunnel connection" in content)
        return current_url, ready
    except OSError as exc:
        logger.debug("Reading cloudflared log failed: %s", exc)
        return current_url, False


def _wait_for_doh_propagation(url: str) -> None:
    m = re.search(r"https://([a-zA-Z0-9\-]+\.trycloudflare\.com)", url)
    if not m:
        return
    domain = m.group(1)
    doh_url = f"https://1.1.1.1/dns-query?name={domain}&type=A"
    for _ in range(12):
        try:
            req = urllib.request.Request(doh_url, headers={"Accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                d = json.loads(resp.read().decode())
                if d.get("Status") == 0 and d.get("Answer"):
                    return
        except (OSError, ValueError) as exc:
            logger.debug("DoH probe pending for %s: %s", domain, exc)
        time.sleep(1.0)


def start_cloudflared_tunnel(port: int) -> Optional[tuple[subprocess.Popen, str]]:
    """Starts a cloudflared quick tunnel and extracts the https:// trycloudflare.com URL."""
    cf_bin = shutil.which("cloudflared") or os.path.expanduser("~/.local/bin/cloudflared")
    if not os.path.exists(cf_bin):
        return None

    log_path = f"/tmp/cf_tunnel_{port}.log"
    if os.path.exists(log_path):
        try:
            os.remove(log_path)
        except OSError as exc:
            logger.debug("Could not remove old tunnel log %s: %s", log_path, exc)

    cmd = [
        cf_bin, "tunnel",
        "--url", f"http://127.0.0.1:{port}",
        "--edge-ip-version", "4",
        "--retries", "10",
        "--logfile", log_path,
    ]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    url: Optional[str] = None
    start = time.time()
    while time.time() - start < 20:
        time.sleep(0.5)
        url, ready = _read_tunnel_log_url(log_path, url)
        if ready or p.poll() is not None:
            break

    if url:
        _wait_for_doh_propagation(url)
        time.sleep(1.0)
        return p, url
    p.terminate()
    return None
