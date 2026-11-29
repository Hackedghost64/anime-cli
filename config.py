"""Configuration module for anime-app."""
from __future__ import annotations
import json
import logging
import os
import shutil
import socket
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _patch_ipv4() -> None:
    """If system lacks working IPv6 connectivity, prefer IPv4 to avoid 3-10s connect timeouts on dual-stack hosts."""
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        s.connect(("2001:4860:4860::8888", 80))
        s.close()
        return
    except OSError as exc:
        logger.debug("IPv6 probe failed (%s); preferring IPv4", exc)

    _orig_getaddrinfo = socket.getaddrinfo

    def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        res = None
        if family in (0, socket.AF_UNSPEC):
            try:
                res = _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
            except OSError as exc:
                logger.debug("IPv4 getaddrinfo fallback failed for %s: %s", host, exc)
        if not res:
            res = _orig_getaddrinfo(host, port, family, type, proto, flags)
        if host == "app.kyotoplayer.com" and res:
            res = sorted(res, key=lambda x: 1 if "104.21.87.227" in str(x[4]) else 0)
        return res

    socket.getaddrinfo = _getaddrinfo


_patch_ipv4()


def _load_config_json(candidates: list[Optional[str]]) -> tuple[Optional[str], Dict[str, Any]]:
    for candidate in candidates:
        if not candidate or not os.path.isfile(candidate):
            continue
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                cfg_data = json.load(f)
            if isinstance(cfg_data, dict):
                return candidate, cfg_data
        except (OSError, ValueError) as exc:
            logger.warning("Failed to parse config file %s: %s", candidate, exc)
    return None, {}


def _migrate_legacy_db(default_db: str) -> None:
    if os.path.exists(default_db):
        return
    old_candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "anime.db"),
        os.path.expanduser("~/.local/lib/python3.10/site-packages/data/anime.db"),
    ]
    for old_path in old_candidates:
        if not os.path.exists(old_path):
            continue
        try:
            shutil.copy2(old_path, default_db)
            return
        except OSError as exc:
            logger.warning("Failed to migrate DB from %s: %s", old_path, exc)


class Settings:
    def __init__(self):
        default_anilab_url = "https://anilab2.amdapi.click/api"
        default_anilab_headers: Dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "os-version": "35",
            "app-id": "com.xo.anilab",
            "app-version": "105",
            "os-id": "",
            "User-Agent": "okhttp/4.12.0",
        }
        default_kyoto_url = "https://api.kyotoplayer.com"
        default_kyoto_headers: Dict[str, str] = {
            "Accept": "application/json",
            "os-version": "36",
            "app-id": "com.kyotoplayer",
            "app-version": "132",
            "User-Agent": "okhttp/4.12.0",
        }
        default_stream_headers: Dict[str, str] = {
            "Referer": "https://play.app/",
            "X-Requested-With": "PLAY",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        default_host = "0.0.0.0"
        default_port = 8000

        config_candidates = [
            os.environ.get("ANIME_CLI_CONFIG"),
            os.path.expanduser("~/.config/anime-cli/config.json"),
            os.path.expanduser("~/.local/share/anime-cli/config.json"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"),
            os.path.join(os.getcwd(), "config.json"),
        ]
        self.config_file, cfg_data = _load_config_json(config_candidates)

        anilab_cfg = cfg_data.get("anilab")
        if isinstance(anilab_cfg, dict):
            default_anilab_url = anilab_cfg.get("base_url", default_anilab_url)
            if isinstance(anilab_cfg.get("headers"), dict):
                default_anilab_headers.update(anilab_cfg["headers"])

        kyoto_cfg = cfg_data.get("kyoto")
        if isinstance(kyoto_cfg, dict):
            default_kyoto_url = kyoto_cfg.get("base_url", default_kyoto_url)
            if isinstance(kyoto_cfg.get("headers"), dict):
                default_kyoto_headers.update(kyoto_cfg["headers"])
            if isinstance(kyoto_cfg.get("stream_headers"), dict):
                default_stream_headers.update(kyoto_cfg["stream_headers"])

        server_cfg = cfg_data.get("server")
        if isinstance(server_cfg, dict):
            default_host = server_cfg.get("host", default_host)
            default_port = int(server_cfg.get("port", default_port))

        self.host = os.environ.get("HOST", default_host)
        self.port = int(os.environ.get("PORT", str(default_port)))
        self.anilab_base_url = os.environ.get("ANILAB_BASE_URL", default_anilab_url)
        self.anilab_headers = default_anilab_headers
        self.kyoto_base_url = os.environ.get("KYOTO_BASE_URL", default_kyoto_url)
        self.kyoto_headers = default_kyoto_headers
        self.stream_headers = default_stream_headers

        user_data_dir = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
        app_data_dir = os.path.join(user_data_dir, "anime-cli")
        os.makedirs(app_data_dir, exist_ok=True)
        default_db = os.path.join(app_data_dir, "anime.db")
        _migrate_legacy_db(default_db)

        self.db_path = os.environ.get("DATABASE_PATH", default_db)

    def get(self, key: str, default: Any = None) -> Any:
        mapping = {
            "anilab.base_url": self.anilab_base_url,
            "anilab.headers": self.anilab_headers,
            "kyoto.base_url": self.kyoto_base_url,
            "kyoto.headers": self.kyoto_headers,
            "server.host": self.host,
            "server.port": self.port,
            "db_path": self.db_path,
        }
        return mapping.get(key, default)

_settings = Settings()

def settings() -> Settings:
    return _settings
