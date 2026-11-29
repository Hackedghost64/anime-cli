#!/usr/bin/env python3
"""
⚡ anime-cli: The Ultimate Anime Streaming & Browser CLI
Direct mobile REST APIs, 1080p Kyoto streaming, AniSkip auto-skipping,
Sub/Dub audio selector, and instant zero-config public tunneling.
"""
from __future__ import annotations
import logging
import os
import sys
import json
import time
import socket
import shutil
import urllib.parse
import webbrowser
import subprocess
import threading
import asyncio
import re
from typing import Any, Dict, List, Optional

# Ensure project root is in sys.path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from anilab.client import AnilabClient
from anilab.kyoto import KyotoResolver
import aniskip
import db
from system import get_local_ip, SleepInhibitor, start_cloudflared_tunnel
# Backward-compatibility aliases (decoupled into system.py)
# get_local_ip = system.get_local_ip
# SleepInhibitor = system.SleepInhibitor
# start_cloudflared_tunnel = system.start_cloudflared_tunnel
try:
    from fastapi import FastAPI, Header, HTTPException, Request
    from fastapi.responses import PlainTextResponse
except ImportError:
    FastAPI = None
    Header = None
    HTTPException = None
    Request = None
    PlainTextResponse = None

# Terminal Colors
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_ORANGE = "\033[38;2;255;100;10m"
C_ORANGE_BG = "\033[48;2;255;100;10;38;2;255;255;255m"
C_GOLD = "\033[38;2;255;184;0m"
C_YELLOW = "\033[38;2;255;222;0m"
C_CYAN = "\033[38;2;0;210;255m"
C_GREEN = "\033[38;2;0;210;106m"
C_RED = "\033[38;2;255;51;75m"

APP_VERSION = "1.2.0"
GITHUB_REPO = "Hackedghost64/anime-cli"
logger = logging.getLogger(__name__)


def _read_update_cache(cache_file: str) -> Dict[str, Any]:
    if not os.path.exists(cache_file):
        return {}
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as exc:
        logger.debug("Failed to read update cache %s: %s", cache_file, exc)
        return {}


def check_for_cli_updates(timeout_sec: float = 1.2) -> Optional[str]:
    """Non-blocking background check for GitHub releases. Throttled to once every 24 hours."""
    try:
        cache_dir = os.path.expanduser("~/.local/share/anime-cli")
        os.makedirs(cache_dir, exist_ok=True)
        cache_file = os.path.join(cache_dir, "update_cache.json")
        now = time.time()

        cached_data = _read_update_cache(cache_file)
        last_check = cached_data.get("last_check", 0)
        latest_version = cached_data.get("latest_version")

        if now - last_check < 86400 and latest_version:
            return latest_version if _is_newer_version(latest_version, APP_VERSION) else None

        import urllib.request
        req = urllib.request.Request(
            f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
            headers={"User-Agent": "anime-cli", "Accept": "application/vnd.github.v3+json"},
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode())
            remote_tag = data.get("tag_name", "").lstrip("v").strip()
            cached_data["last_check"] = now
            cached_data["latest_version"] = remote_tag
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(cached_data, f)
            if remote_tag and _is_newer_version(remote_tag, APP_VERSION):
                return remote_tag
    except (OSError, ValueError, KeyError) as exc:
        logger.debug("CLI update check skipped: %s", exc)
    return None

def _is_newer_version(remote: str, current: str) -> bool:
    try:
        r_parts = [int(p) for p in remote.split(".") if p.isdigit()]
        c_parts = [int(p) for p in current.split(".") if p.isdigit()]
        return r_parts > c_parts
    except Exception:
        return False

def banner():
    print(f"""
{C_ORANGE}{C_BOLD}  ██████╗ ██╗  ██╗██╗███╗   ██╗███████╗███████╗██╗     ██████╗██╗     ██╗
  ██╔════╝ ██║  ██║██║████╗  ██║██╔════╝██╔════╝██║    ██╔════╝██║     ██║
  ███████╗ ███████║██║██╔██╗ ██║███████╗█████╗  ██║    ██║     ██║     ██║
  ╚════██║ ██╔══██║██║██║╚██╗██║╚════██║██╔══╝  ██║    ██║     ██║     ██║
  ███████║ ██║  ██║██║██║ ╚████║███████║███████╗██║    ╚██████╗███████╗██║
  ╚══════╝ ╚═╝  ╚═╝╚═╝╚═╝  ╚═══╝╚══════╝╚══════╝╚═╝     ╚═════╝╚══════╝╚═╝{C_RESET}
    {C_DIM}Direct API · 1080p Kyoto · AniSkip Auto-Skip · Sub/Dub where available · Zero-Config{C_RESET}
""")
    newer_ver = check_for_cli_updates()
    if newer_ver:
        print(f"  {C_GOLD}⚡ Update available: v{APP_VERSION} → v{newer_ver}! Run {C_BOLD}anime-cli --update{C_RESET}{C_GOLD} to upgrade.{C_RESET}\n")



def print_qr_code(url: str):
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except (ImportError, ValueError) as exc:
        logger.debug("QR code rendering skipped: %s", exc)


def fzf_select(options: List[str], prompt: str = "Select > ", preview_cmd: Optional[str] = None) -> Optional[int]:
    """Interactively select an option using fzf, or fallback to clean numeric prompt."""
    if shutil.which("fzf"):
        cmd = ["fzf", "--ansi", f"--prompt={prompt}", "--reverse", "--height=45%", "--cycle"]
        if preview_cmd:
            cmd.extend(["--preview", preview_cmd])
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            out, _ = p.communicate(input="\n".join(options))
            if p.returncode == 0 and out.strip():
                return options.index(out.strip())
            return None
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            logger.debug("fzf_select failed (%s); falling back to numeric prompt", exc)

    # Fallback numbered prompt
    print(f"\n{C_BOLD}{prompt}{C_RESET}")
    for i, opt in enumerate(options[:25], 1):
        print(f"  {C_CYAN}[{i:2d}]{C_RESET} {opt}")
    try:
        choice = input(f"\n{C_ORANGE}Enter number (1-{min(len(options), 25)}): {C_RESET}").strip()
        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(options):
                return idx
    except (KeyboardInterrupt, EOFError):
        pass
    return None

def parse_range_selection(raw: str, max_count: int) -> List[int]:
    """Parses range strings like '1-12', '1,3,5', or 'all' into 0-indexed list of integers."""
    raw = raw.strip().lower()
    if raw in ("all", "*"):
        return list(range(max_count))
    indices = set()
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    for p in parts:
        if "-" in p:
            sub = p.split("-")
            if len(sub) == 2 and sub[0].isdigit() and sub[1].isdigit():
                start = max(1, int(sub[0]))
                end = min(max_count, int(sub[1]))
                for n in range(start, end + 1):
                    indices.add(n - 1)
        elif p.isdigit():
            val = int(p)
            if 1 <= val <= max_count:
                indices.add(val - 1)
    return sorted(list(indices))

def fzf_multi_select(options: List[str], prompt: str = "Select (TAB to pick multiple, Enter to confirm) > ") -> List[int]:
    """Interactively select multiple options using fzf -m, or fallback to range/number input."""
    if shutil.which("fzf"):
        cmd = [
            "fzf", "-m", "--ansi", f"--prompt={prompt}",
            "--reverse", "--height=50%", "--cycle",
            "--header=TAB: select/deselect | Shift-TAB: toggle all | Enter: confirm selection",
        ]
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            out, _ = p.communicate(input="\n".join(options))
            if p.returncode != 0 or not out.strip():
                return []
            selected_lines = [line.strip() for line in out.strip().split("\n") if line.strip()]
            option_index = {opt: idx for idx, opt in enumerate(options)}
            return sorted({option_index[s] for s in selected_lines if s in option_index})
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("fzf_multi_select failed (%s); falling back to range prompt", exc)

    # Fallback to range / list input (e.g. 1-12, 1,3,5, all)
    print(f"\n{C_BOLD}{prompt}{C_RESET}")
    print(f"{C_DIM}Tip: Enter numbers or ranges like '1-12', '1,3,5', or 'all'{C_RESET}\n")
    for i, opt in enumerate(options, 1):
        print(f"  {C_CYAN}[{i:2d}]{C_RESET} {opt}")
    try:
        raw = input(f"\n{C_ORANGE}Enter episode(s) to download: {C_RESET}").strip()
        if not raw:
            return []
        return parse_range_selection(raw, len(options))
    except (KeyboardInterrupt, EOFError):
        return []





# -----------------------------------------------------------------------------
# COMMAND: stream / server (Headless API server)
# -----------------------------------------------------------------------------
def cmd_stream(port: int = 8000, host: str = "0.0.0.0", keep_awake: bool = True):
    banner()
    print(f"{C_GREEN}⚡ Running headless anime streaming backend on port {port}...{C_RESET}\n")
    inhibitor = SleepInhibitor() if keep_awake else None
    if inhibitor:
        inhibitor.start()
        print(f"  • {C_BOLD}Power State:{C_RESET} {C_GREEN}☕ Sleep & lid-close suspend inhibited (PC stays awake){C_RESET}\n")
    try:
        import uvicorn
        from main import app
        uvicorn.run(app, host=host, port=port, timeout_keep_alive=75)
    finally:
        if inhibitor:
            inhibitor.stop()

# -----------------------------------------------------------------------------
# COMMAND: browser (Launches Web UI with optional --share tunnel)
# -----------------------------------------------------------------------------
def cmd_browser(port: int = 8000, share: bool = False, open_browser: bool = True, keep_awake: bool = True):
    banner()
    local_ip = get_local_ip()
    local_url = f"http://localhost:{port}"
    wifi_url = f"http://{local_ip}:{port}"

    print(f"{C_BOLD}🚀 Starting Shinsei Anime Web Server...{C_RESET}")
    print(f"  • {C_BOLD}Local PC:{C_RESET}     {C_CYAN}{local_url}{C_RESET}")
    print(f"  • {C_BOLD}Home Wi-Fi:{C_RESET}   {C_CYAN}{wifi_url}{C_RESET}")

    inhibitor = SleepInhibitor() if keep_awake else None
    if inhibitor:
        inhibitor.start()
        print(f"  • {C_BOLD}Power State:{C_RESET} {C_GREEN}☕ Sleep & lid-close suspend inhibited (PC stays awake while streaming){C_RESET}")

    # 1. Start Uvicorn backend in background thread first so port is actively listening
    import uvicorn
    from main import app
    config = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", timeout_keep_alive=75)
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    # Wait until Uvicorn has bound and is accepting requests
    probe_start = time.time()
    while time.time() - probe_start < 5.0:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except (OSError, ConnectionRefusedError):
            time.sleep(0.1)

    tunnel_proc = None
    tunnel_url = None

    if share:
        print(f"\n{C_ORANGE}⏳ Establishing secure public tunnel (--share)...{C_RESET}")
        res = start_cloudflared_tunnel(port)
        if res:
            tunnel_proc, tunnel_url = res
            print(f"\n{C_GREEN}{C_BOLD}✨ PUBLIC SHARE LINK ACTIVE (Stream anywhere):{C_RESET}")
            print(f"  {C_BOLD}{C_ORANGE_BG} {tunnel_url} {C_RESET}\n")
            print(f"{C_DIM}Scan QR code with phone camera to stream on mobile data or Wi-Fi:{C_RESET}")
            print_qr_code(tunnel_url)
        else:
            print(f"{C_RED}Could not establish tunnel. Accessible over Wi-Fi only.{C_RESET}")
    else:
        print(f"\n{C_DIM}Scan QR to stream on phone over home Wi-Fi:{C_RESET}")
        print_qr_code(wifi_url)
        print(f"{C_DIM}💡 Tip: If phone says 'site can't be reached' on Wi-Fi, run: sudo ufw allow {port}/tcp{C_RESET}")
        print(f"{C_DIM}         Or stream with zero-config public tunnel: anime-cli -s{C_RESET}\n")

    # Launch browser
    if open_browser:
        target_url = tunnel_url if (share and tunnel_url) else local_url
        threading.Timer(1.2, lambda: webbrowser.open(target_url)).start()

    try:
        while server_thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        server.should_exit = True
    finally:
        server.should_exit = True
        if tunnel_proc:
            try:
                tunnel_proc.terminate()
                tunnel_proc.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError) as exc:
                logger.debug("Tunnel process cleanup error: %s", exc)
        if inhibitor:
            inhibitor.stop()

def create_sync_app(token: str, sync_done_event: Optional[threading.Event] = None, sync_stats: Optional[dict] = None) -> Any:
    if FastAPI is None:
        raise RuntimeError("FastAPI is required for the P2P sync server. Install it with: pip install fastapi uvicorn")
    sync_app = FastAPI()
    if sync_stats is None:
        sync_stats = {"received": 0, "sent": 0}

    @sync_app.post("/api/sync")
    async def handle_p2p_sync(request: Request, x_sync_token: Optional[str] = Header(None)):
        if x_sync_token != token:
            raise HTTPException(status_code=401, detail="Invalid sync token")

        data = await request.json()
        client_ts = int(data.get("client_timestamp") or time.time())
        phone_deltas = data.get("progress_deltas") or []

        # Merge phone deltas into PC SQLite using relative age conflict resolution
        merged_count = await db.merge_progress_deltas(phone_deltas, client_timestamp=client_ts)
        sync_stats["received"] = len(phone_deltas)

        # Merge phone watchlist deltas
        phone_watchlist = data.get("watchlist_deltas") or []
        watchlist_merged = await db.merge_watchlist_deltas(phone_watchlist, client_timestamp=client_ts)

        # Get PC progress records
        pc_progress = await db.get_all_progress()
        sync_stats["sent"] = len(pc_progress)

        # Get PC watchlist records
        pc_watchlist = await db.get_all_watchlist()

        # Check for provider bundle script update
        latest_script = None
        candidates = [
            os.path.join(os.path.dirname(__file__), "android/app/src/main/assets/provider.bundle.js"),
            os.path.join(os.path.dirname(__file__), "provider.bundle.js")
        ]
        for sp in candidates:
            if os.path.exists(sp):
                try:
                    with open(sp, "r", encoding="utf-8") as f:
                        latest_script = f.read()
                        if latest_script:
                            break
                except OSError as exc:
                    logger.debug("Could not read provider bundle %s: %s", sp, exc)

        # Trigger clean server exit in 600ms if event provided
        if sync_done_event:
            threading.Timer(0.6, sync_done_event.set).start()

        return {
            "ok": True,
            "merged": merged_count,
            "server_timestamp": int(time.time()),
            "progress_deltas": pc_progress,
            "watchlist_deltas": pc_watchlist,
            "latest_script": latest_script
        }

    @sync_app.get("/provider.bundle.js", response_class=PlainTextResponse)
    async def get_provider_bundle():
        candidates = [
            os.path.join(os.path.dirname(__file__), "android/app/src/main/assets/provider.bundle.js"),
            os.path.join(os.path.dirname(__file__), "provider.bundle.js")
        ]
        for sp in candidates:
            if os.path.exists(sp):
                with open(sp, "r", encoding="utf-8") as f:
                    return f.read()
        raise HTTPException(status_code=404, detail="provider.bundle.js not found")

    return sync_app

# -----------------------------------------------------------------------------
# COMMAND: sync (P2P Watch History Sync with Shinsei Mobile App)
# -----------------------------------------------------------------------------
def cmd_sync(port: int = 8088):
    import secrets
    import uvicorn

    banner()
    local_ip = get_local_ip()
    token = secrets.token_urlsafe(16)
    qr_payload = f"shinsei://sync?host={local_ip}&port={port}&token={token}"

    print(f"{C_BOLD}⚡ P2P MOBILE WATCH HISTORY SYNC (Shinsei Android App){C_RESET}")
    print(f"  • {C_BOLD}Server Address:{C_RESET} http://{local_ip}:{port}")
    print(f"  • {C_BOLD}Auth Token:{C_RESET}     {token}")
    print(f"  • {C_DIM}Run this command anytime using: {C_BOLD}anime-cli -s{C_RESET} or {C_BOLD}anime-cli sync{C_RESET}")
    print(f"  • {C_DIM}Connect your phone to the same Wi-Fi network as this PC.{C_RESET}\n")

    print(f"{C_ORANGE}Scan this QR code with the Shinsei Android app (Sync Tab or SYNC button):{C_RESET}")
    print_qr_code(qr_payload)

    sync_done_event = threading.Event()
    sync_stats = {"received": 0, "sent": 0}
    sync_app = create_sync_app(token, sync_done_event, sync_stats)

    config = uvicorn.Config(sync_app, host="0.0.0.0", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    print(f"{C_CYAN}Waiting for Shinsei Android App to scan QR code (Press Ctrl+C to cancel)...{C_RESET}")
    try:
        while not sync_done_event.is_set():
            time.sleep(0.2)
        print(f"\n{C_GREEN}{C_BOLD}✓ P2P Synchronization successful!{C_RESET}")
        print(f"  • Received from phone: {sync_stats['received']} records")
        print(f"  • Sent to phone:       {sync_stats['sent']} records")
        print(f"  • Watch history is now 100% synchronized.\n")
    except KeyboardInterrupt:
        print("\nSync cancelled.")
    finally:
        server.should_exit = True
        time.sleep(0.3)

def cmd_init(port: int = 8088):
    print(f"\n{C_GOLD}Note: Mobile app initialization is automatic! The Android app works completely out-of-the-box.{C_RESET}")
    print(f"{C_CYAN}Starting P2P watch history synchronization instead...{C_RESET}\n")
    cmd_sync(port=port)

# -----------------------------------------------------------------------------
# COMMAND: update (Check and apply updates for anime-cli & anime-lite)
# -----------------------------------------------------------------------------
def cmd_update():
    banner()
    print(f"{C_BOLD}🔄 Checking for updates for anime-cli & anime-lite...{C_RESET}\n")

    is_git = False
    git_dir = BASE_DIR
    if os.path.isdir(os.path.join(git_dir, ".git")):
        is_git = True
    elif subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=os.getcwd(), capture_output=True).returncode == 0:
        is_git = True
        git_dir = os.getcwd()

    if is_git:
        print(f"  • {C_CYAN}Git repository detected at:{C_RESET} {git_dir}")
        print(f"  • {C_BOLD}Pulling latest changes from origin/main...{C_RESET}")
        ret = subprocess.run(["git", "pull", "--ff-only", "origin", "main"], cwd=git_dir)
        if ret.returncode != 0:
            print(f"{C_YELLOW}Direct fast-forward failed. Trying git pull...{C_RESET}")
            ret2 = subprocess.run(["git", "pull", "origin", "main"], cwd=git_dir)
            if ret2.returncode != 0:
                print(f"{C_RED}Git pull encountered conflicts or error.{C_RESET}")
                return

        print(f"  • {C_GREEN}Repository updated to latest commit.{C_RESET}")

        # Update Python package
        print(f"  • {C_BOLD}Updating Python package (pip install -e .)...{C_RESET}")
        subprocess.run([sys.executable, "-m", "pip", "install", "-e", "."], cwd=git_dir, capture_output=True)

        # Build C lite if make & gcc present
        if shutil.which("make") and (shutil.which("gcc") or shutil.which("clang")):
            print(f"  • {C_BOLD}Compiling and installing anime-lite (C Edition)...{C_RESET}")
            make_ret = subprocess.run(["make", "install-lite"], cwd=git_dir)
            if make_ret.returncode == 0:
                print(f"  • {C_GREEN}anime-lite successfully recompiled & installed to ~/.local/bin/anime-lite{C_RESET}")

        # Sync config.json into android assets
        android_assets = os.path.join(git_dir, "android/app/src/main/assets")
        if os.path.isdir(android_assets) and os.path.isfile(os.path.join(git_dir, "config.json")):
            shutil.copy2(os.path.join(git_dir, "config.json"), os.path.join(android_assets, "config.json"))
            print(f"  • {C_GREEN}config.json synced into Android assets.{C_RESET}")

        print(f"\n{C_GREEN}{C_BOLD}✓ All CLI tiers updated successfully to the latest release!{C_RESET}\n")
    else:
        print(f"  • {C_BOLD}Upgrading anime-cli via pip...{C_RESET}")
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--user", f"git+https://github.com/{GITHUB_REPO}.git"]
        subprocess.run(cmd)
        print(f"\n{C_GREEN}{C_BOLD}✓ anime-cli upgraded via pip!{C_RESET}\n")

# -----------------------------------------------------------------------------
# COMMAND: clear-data (Clear all saved progress, history, watchlist, and cache)
# -----------------------------------------------------------------------------
def _remove_data_files() -> List[str]:
    removed: List[str] = []
    user_data_dir = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    data_dirs = [
        os.path.join(user_data_dir, "anime-cli"),
        os.path.expanduser("~/.local/share/anime-cli"),
    ]
    seen_dirs = set()
    files_to_remove = ["anime.db", "anime.db-wal", "anime.db-shm", "history.json", "update_cache.json"]
    for d in data_dirs:
        abs_d = os.path.abspath(d)
        if abs_d in seen_dirs or not os.path.isdir(abs_d):
            continue
        seen_dirs.add(abs_d)
        for fname in files_to_remove:
            fpath = os.path.join(abs_d, fname)
            if not os.path.exists(fpath):
                continue
            try:
                os.remove(fpath)
                removed.append(f"Removed {fname} ({fpath})")
            except OSError as exc:
                logger.debug("Failed to remove %s: %s", fpath, exc)
    return removed


def _clean_temp_player_files() -> int:
    import glob
    import tempfile
    temp_dir = tempfile.gettempdir()
    patterns = [
        os.path.join(temp_dir, "anime_cli_prog_*"),
        os.path.join(temp_dir, "anime_cli_mpv_*"),
        os.path.join(temp_dir, "anime_lite_prog_*"),
        os.path.join(temp_dir, "anime_lite_mpv_*"),
    ]
    temp_count = 0
    for pattern in patterns:
        for tfile in glob.glob(pattern):
            try:
                os.remove(tfile)
                temp_count += 1
            except OSError as exc:
                logger.debug("Failed to remove temp file %s: %s", tfile, exc)
    return temp_count


def cmd_clear_data(force: bool = False):
    banner()
    print(f"{C_BOLD}🗑️  Clear All Saved CLI Player Data{C_RESET}\n")
    print("This will permanently remove:")
    print(f"  • {C_CYAN}Watch History & Resume Progress{C_RESET} (anime-cli & anime-lite)")
    print(f"  • {C_CYAN}Watchlist Entries{C_RESET}")
    print(f"  • {C_CYAN}Update & Network Cache Files{C_RESET}")
    print(f"  • {C_CYAN}Temporary Player Session Files{C_RESET}\n")

    if not force:
        try:
            confirm = input(f"{C_YELLOW}Are you sure you want to proceed? [y/N]: {C_RESET}").strip().lower()
            if confirm not in ("y", "yes"):
                print(f"{C_DIM}Action cancelled. No data was deleted.{C_RESET}\n")
                return
        except (KeyboardInterrupt, EOFError):
            print(f"\n{C_DIM}Action cancelled.{C_RESET}\n")
            return

    cleared: List[str] = []
    try:
        counts = asyncio.run(db.clear_all_data())
        cleared.append(f"Cleared database tables (watch_progress: {counts.get('watch_progress', 0)}, watchlist: {counts.get('watchlist', 0)})")
    except Exception as exc:
        logger.debug("DB clear_all_data skipped: %s", exc)

    cleared.extend(_remove_data_files())

    try:
        db.reset_db_state()
    except Exception as exc:
        logger.debug("DB reset_db_state skipped: %s", exc)

    temp_count = _clean_temp_player_files()
    if temp_count > 0:
        cleared.append(f"Cleaned {temp_count} temporary player session file(s)")

    print(f"\n{C_GREEN}✓ Successfully cleared all saved CLI player data:{C_RESET}")
    if cleared:
        for item in cleared:
            print(f"  • {item}")
    else:
        print("  • No existing saved data files were found (already clean).")
    print(f"\n{C_BOLD}Your CLI players are now in a fresh state.{C_RESET}\n")

# -----------------------------------------------------------------------------
# COMMAND: build-apk (Build Shinsei Android APK with Gradle & Optional ADB Install)
# -----------------------------------------------------------------------------
def _find_android_dir() -> Optional[str]:
    candidates = [os.path.join(BASE_DIR, "android"), os.path.join(os.getcwd(), "android")]
    cur = os.getcwd()
    for _ in range(4):
        cand = os.path.join(cur, "android")
        if cand not in candidates:
            candidates.append(cand)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    for cand in candidates:
        if os.path.isdir(cand) and os.path.exists(os.path.join(cand, "gradlew")):
            return cand
    return None


def _install_apk_via_adb(out_apk_path: str, install: bool) -> None:
    if not install and not shutil.which("adb"):
        return
    if not install:
        try:
            ans = input(f"\n{C_CYAN}Would you like to install the APK to your connected phone now? (Y/n): {C_RESET}").strip().lower()
            install = ans in ("", "y", "yes")
        except (KeyboardInterrupt, EOFError):
            return
    if not install or not os.path.exists(out_apk_path):
        return

    adb_bin = shutil.which("adb")
    if not adb_bin:
        print(f"{C_RED}ADB not found in PATH. Install with: sudo apt install adb{C_RESET}")
        return

    print(f"\n{C_CYAN}Checking connected devices via ADB...{C_RESET}")
    res = subprocess.run([adb_bin, "devices"], capture_output=True, text=True)
    lines = [l for l in res.stdout.strip().split("\n")[1:] if l.strip() and "\tdevice" in l]
    if not lines:
        print(f"{C_GOLD}No authorized device found via ADB. Connect your phone with USB debugging enabled.{C_RESET}")
        return

    dev_id = lines[0].split()[0]
    print(f"{C_GREEN}Found connected device: {dev_id}{C_RESET}")
    print(f"{C_CYAN}Installing APK (check your phone screen if 'Install via USB' appears)...{C_RESET}")
    i_ret = subprocess.run([adb_bin, "-s", dev_id, "install", "-r", "-d", "-g", out_apk_path], capture_output=True, text=True)
    output_msg = (i_ret.stdout + " " + i_ret.stderr).strip()

    if i_ret.returncode == 0 and "INSTALL_FAILED" not in output_msg.upper():
        print(f"\n{C_GREEN}{C_BOLD}✓ Shinsei Anime app successfully installed on {dev_id}!{C_RESET}")
        subprocess.run([adb_bin, "-s", dev_id, "shell", "am", "start", "-n", "com.shinsei.anime/.ui.MainActivity"], capture_output=True)
        print(f"{C_CYAN}  • Launched Shinsei Anime on your phone!{C_RESET}\n")
        return

    if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in output_msg:
        print(f"{C_YELLOW}Signature mismatch with existing app. Performing clean re-install...{C_RESET}")
        subprocess.run([adb_bin, "-s", dev_id, "uninstall", "com.shinsei.anime"], capture_output=True)
        i_ret2 = subprocess.run([adb_bin, "-s", dev_id, "install", "-r", "-g", out_apk_path], capture_output=True, text=True)
        if i_ret2.returncode == 0 and "INSTALL_FAILED" not in (i_ret2.stdout + i_ret2.stderr).upper():
            print(f"\n{C_GREEN}{C_BOLD}✓ Re-install successful!{C_RESET}")
            subprocess.run([adb_bin, "-s", dev_id, "shell", "am", "start", "-n", "com.shinsei.anime/.ui.MainActivity"], capture_output=True)
            print(f"{C_CYAN}  • Launched Shinsei Anime on your phone!{C_RESET}\n")
        else:
            print(f"\n{C_RED}ADB installation failed after uninstall: {i_ret2.stderr or i_ret2.stdout}{C_RESET}\n")
    else:
        print(f"\n{C_RED}ADB installation failed: {output_msg}{C_RESET}")
        print(f"{C_YELLOW}Tip: Ensure phone screen is unlocked and 'Install via USB' is allowed in Developer Options.{C_RESET}\n")


def cmd_build_apk(release: bool = True, install: bool = False):
    banner()
    android_dir = _find_android_dir()
    if not android_dir:
        print(f"{C_RED}Error: Android project directory not found.{C_RESET}")
        print(f"{C_YELLOW}Ensure you run this command inside the anime-cli repository containing the 'android/' folder.{C_RESET}")
        return
    if not shutil.which("java"):
        print(f"{C_RED}Error: Java (JDK 17+) is required to compile the Android app.{C_RESET}")
        print(f"Install JDK with: {C_BOLD}sudo apt install -y openjdk-17-jdk{C_RESET}")
        return

    for c_path in (os.path.join(BASE_DIR, "config.json"), os.path.join(os.getcwd(), "config.json")):
        if os.path.isfile(c_path):
            assets_dir = os.path.join(android_dir, "app/src/main/assets")
            os.makedirs(assets_dir, exist_ok=True)
            shutil.copy2(c_path, os.path.join(assets_dir, "config.json"))
            print(f"  • {C_BOLD}Config Sync:{C_RESET} {C_GREEN}config.json synced into Android assets{C_RESET}")
            break

    os.chmod(os.path.join(android_dir, "gradlew"), 0o755)
    build_type = "Release (R8 Minified)" if release else "Debug"
    gradle_task = "assembleRelease" if release else "assembleDebug"
    out_apk_rel = "app/build/outputs/apk/release/app-release.apk" if release else "app/build/outputs/apk/debug/app-debug.apk"
    out_apk_path = os.path.join(android_dir, out_apk_rel)

    print(f"{C_BOLD}🚀 Compiling Shinsei Anime Android App ({build_type})...{C_RESET}")
    print(f"  • {C_BOLD}Gradle Task:{C_RESET} {C_CYAN}./gradlew {gradle_task}{C_RESET}")
    print(f"  • {C_BOLD}Directory:{C_RESET}   {android_dir}\n")

    try:
        ret = subprocess.run(["./gradlew", gradle_task], cwd=android_dir)
        if ret.returncode != 0:
            print(f"\n{C_RED}{C_BOLD}✗ Build failed with exit code {ret.returncode}{C_RESET}")
            return
    except (OSError, subprocess.SubprocessError) as e:
        print(f"\n{C_RED}{C_BOLD}✗ Build execution error: {e}{C_RESET}")
        return

    if os.path.exists(out_apk_path):
        size_mb = os.path.getsize(out_apk_path) / (1024 * 1024)
        print(f"\n{C_GREEN}{C_BOLD}✓ Build successful!{C_RESET}")
        print(f"  • {C_BOLD}Output APK:{C_RESET} {C_ORANGE}{out_apk_path}{C_RESET}")
        print(f"  • {C_BOLD}Size:{C_RESET}       {size_mb:.2f} MB")
    else:
        print(f"\n{C_GREEN}{C_BOLD}✓ Build finished successfully.{C_RESET}")

    _install_apk_via_adb(out_apk_path, install)

# -----------------------------------------------------------------------------
# COMMAND: terminal player (The 10x better ani-cli)
# -----------------------------------------------------------------------------
async def _resolve_continue_watching(kyoto: KyotoResolver):
    items = await db.get_continue_watching(limit=1)
    if not items:
        print(f"{C_RED}No watch history found. Please search for an anime title.{C_RESET}")
        return None
    last = items[0]
    anime_id = str(last.get("anime_id"))
    anime_title = last.get("anime_title") or f"Anime #{anime_id}"
    anime_poster = last.get("anime_poster", "")
    last_ep_id = str(last.get("ep_id", ""))
    last_ep_num = str(last.get("ep_num", "1"))
    last_pos = float(last.get("position", 0.0))
    last_dur = float(last.get("duration", 0.0))

    print(f"\n{C_GREEN}Found Continue Watching: {C_BOLD}{anime_title}{C_RESET}")
    print(f"{C_CYAN}Fetching episode list...{C_RESET}")
    episodes = await kyoto.get_episodes(anime_id)
    if not episodes:
        print(f"{C_RED}No episodes available for this title.{C_RESET}")
        return None

    cur_idx = next(
        (idx for idx, ep in enumerate(episodes) if str(ep.get("id")) == last_ep_id or str(ep.get("num")) == last_ep_num),
        0,
    )
    is_completed = (last_dur > 0 and (last_pos / last_dur) >= 0.90) or (last_pos >= 1200 and (last_dur - last_pos) <= 60)
    if is_completed and cur_idx + 1 < len(episodes):
        cur_idx += 1
        episode = episodes[cur_idx]
        resume_position = 0.0
        print(f"{C_GOLD}▶ Episode {last_ep_num} was completed. Starting Episode {episode.get('num', cur_idx + 1)}{C_RESET}")
    else:
        episode = episodes[cur_idx]
        resume_position = last_pos
        print(f"{C_GOLD}▶ Resuming Episode {episode.get('num', last_ep_num)} at {int(resume_position // 60):02d}:{int(resume_position % 60):02d}{C_RESET}")

    return anime_id, anime_title, anime_poster, episodes, cur_idx, resume_position


async def _select_anime_interactive(anilab: AnilabClient, query: Optional[str]):
    if not query:
        query = input(f"{C_ORANGE}{C_BOLD}Search Anime > {C_RESET}").strip()
        if not query:
            print("No query entered. Exiting.")
            return None
    print(f"\n{C_CYAN}Searching catalog for '{query}'...{C_RESET}")
    results = await anilab.search(query)
    if not results:
        print(f"{C_RED}No anime found matching '{query}'.{C_RESET}")
        return None
    if len(results) == 1:
        return results[0]
    options = []
    for p in results:
        title = p.get("title") or f"Anime #{p.get('id')}"
        typ = p.get("type") or "TV"
        sc = f"★{p.get('score')}" if p.get("score") else ""
        options.append(f"{title} ({typ}) {sc}".strip())
    sel_idx = fzf_select(options, prompt="Select Anime > ")
    return results[sel_idx] if sel_idx is not None else None


def _format_episode_options(episodes: List[Dict[str, Any]], prog_map: Dict[str, Any]) -> List[str]:
    ep_options: List[str] = []
    for e in episodes:
        num = str(e.get("num", "?"))
        name = e.get("name") or f"Episode {num}"
        tag = ""
        p = prog_map.get(str(e.get("id")))
        if p:
            pos = float(p.get("position", 0.0))
            dur = float(p.get("duration", 0.0))
            if dur > 0 and (pos / dur) >= 0.88:
                tag = " [WATCHED]"
            elif pos > 10:
                tag = f" [{int(pos // 60):02d}:{int(pos % 60):02d}]"
        ep_options.append(f"#{num} - {name}{tag}")
    return ep_options


def _find_episode_index(episodes: List[Dict[str, Any]], ep_num: Optional[int]) -> int:
    for idx, e in enumerate(episodes):
        if str(e.get("num")) == str(ep_num):
            return idx
    return 0


async def _run_batch_download(
    kyoto: KyotoResolver,
    anime_id: str,
    anime_title: str,
    episodes: List[Dict[str, Any]],
    ep_options: List[str],
    ep_num: Optional[int],
    dub_pref: Optional[bool],
) -> None:
    if ep_num is not None:
        download_indices = [_find_episode_index(episodes, ep_num)]
    else:
        download_indices = fzf_multi_select(
            ep_options,
            prompt="Select Episode(s) to download (TAB to select multiple, Enter to confirm) > ",
        )
        if not download_indices:
            print("No episodes selected for download.")
            return

    active_dub_pref = dub_pref
    if active_dub_pref is None:
        first_ep = episodes[download_indices[0]]
        probe_servers = await kyoto.get_servers(anime_id, str(first_ep.get("id")))
        has_sub = any(s.get("lang") == "sub" for s in probe_servers)
        has_dub = any(s.get("lang") == "dub" for s in probe_servers)
        if has_sub and has_dub:
            choice = fzf_select(["🇯🇵 SUB - Japanese Audio with Subtitles", "🇺🇸 DUB - English Audio"], prompt="Choose Audio for Download(s) > ")
            active_dub_pref = choice == 1
        else:
            active_dub_pref = has_dub

    successful_downloads = []
    safe_title = "".join(c for c in anime_title if c.isalnum() or c in " -_").strip()
    for item_idx, ep_idx in enumerate(download_indices, 1):
        cur_ep = episodes[ep_idx]
        c_ep_id = str(cur_ep.get("id"))
        c_ep_num = str(cur_ep.get("num", ep_idx + 1))
        c_ep_name = cur_ep.get("name") or f"Episode {c_ep_num}"

        print(f"\n{C_BOLD}{C_GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━{C_RESET}")
        print(f"{C_BOLD}📥 [{item_idx}/{len(download_indices)}] Downloading: #{c_ep_num} - {c_ep_name}{C_RESET}")
        print(f"{C_BOLD}{C_GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━{C_RESET}")

        servers = await kyoto.get_servers(anime_id, c_ep_id)
        if not servers:
            print(f"{C_RED}No servers found for Episode {c_ep_num}. Skipping.{C_RESET}")
            continue
        subs = [s for s in servers if s.get("lang") == "sub"]
        dubs = [s for s in servers if s.get("lang") == "dub"]
        sel_srv = dubs[0] if (active_dub_pref and dubs) else (subs[0] if (not active_dub_pref and subs) else servers[0])

        stream_res = await kyoto.resolve_stream(anime_id, sel_srv.get("id"))
        stream_url = stream_res.get("url")
        if not stream_url:
            print(f"{C_RED}Failed to resolve stream for Episode {c_ep_num}. Skipping.{C_RESET}")
            continue

        filename = f"{safe_title} - Ep {c_ep_num}.mp4"
        print(f"{C_ORANGE}Saving 1080p MP4 to '{filename}' via FFmpeg...{C_RESET}")
        ret = subprocess.run([
            "ffmpeg", "-y", "-headers", "Referer: https://play.app/\r\n",
            "-i", stream_url, "-c", "copy", "-bsf:a", "aac_adtstoasc", filename,
        ])
        if ret.returncode == 0:
            print(f"{C_GREEN}✓ Successfully downloaded: {filename}{C_RESET}")
            successful_downloads.append(filename)
        else:
            print(f"{C_RED}FFmpeg download failed for Episode {c_ep_num}.{C_RESET}")

    print(f"\n{C_BOLD}{C_GREEN}🎉 Batch download finished! ({len(successful_downloads)}/{len(download_indices)} episodes downloaded successfully){C_RESET}\n")


def _select_episode_server(servers: List[Dict[str, Any]], active_dub_pref: Optional[bool]) -> tuple[Dict[str, Any], Optional[bool]]:
    from collections import OrderedDict
    subs = [s for s in servers if s.get("lang") == "sub"]
    dubs = [s for s in servers if s.get("lang") == "dub"]
    lang_groups: Dict[str, List[Dict[str, Any]]] = OrderedDict()
    for s in servers:
        lang_groups.setdefault(s.get("lang_code") or s.get("lang", "sub"), []).append(s)

    if active_dub_pref is True:
        if dubs:
            print(f"{C_GOLD}Using English Dub{C_RESET}")
            return dubs[0], True
        print(f"{C_RED}English Dub unavailable for this episode. Falling back to Japanese Sub.{C_RESET}")
        return (subs[0] if subs else servers[0]), True

    if active_dub_pref is False:
        jpn_subs = [s for s in subs if s.get("lang_code") == "jpn"]
        if jpn_subs:
            print(f"{C_GOLD}Using Japanese Sub{C_RESET}")
            return jpn_subs[0], False
        if subs:
            print(f"{C_GOLD}Using {subs[0].get('flag', '')} {subs[0].get('language', 'Sub')}{C_RESET}")
            return subs[0], False
        print(f"{C_RED}Japanese Sub unavailable for this episode. Falling back to English Dub.{C_RESET}")
        return (dubs[0] if dubs else servers[0]), False

    if len(lang_groups) > 2:
        lang_keys = list(lang_groups.keys())
        audio_opts = [
            f"{lang_groups[lc][0].get('flag', '')} {lang_groups[lc][0].get('language', lc.upper())} "
            f"({'DUB' if lang_groups[lc][0].get('lang') == 'dub' else 'SUB'}) — {len(lang_groups[lc])} server{'s' if len(lang_groups[lc]) > 1 else ''}"
            for lc in lang_keys
        ]
        choice = fzf_select(audio_opts, prompt="Choose Language > ")
        chosen_group = lang_groups[lang_keys[choice or 0]]
        return chosen_group[0], (chosen_group[0].get("lang") == "dub")

    if subs and dubs:
        audio_opts = [
            f"🇯🇵 SUB - Japanese Audio with Subtitles ({len(subs)} server{'s' if len(subs) > 1 else ''})",
            f"🇺🇸 DUB - English Audio ({len(dubs)} server{'s' if len(dubs) > 1 else ''})",
        ]
        choice = fzf_select(audio_opts, prompt="Choose Audio > ")
        return (dubs[0], True) if choice == 1 else (subs[0], False)

    if dubs:
        print(f"{C_GOLD}Audio: English DUB (only option available){C_RESET}")
        return dubs[0], True

    print(f"{C_GOLD}Audio: Japanese SUB (only option available){C_RESET}")
    return (subs[0] if subs else servers[0]), False


async def _resolve_stream_candidate(
    kyoto: KyotoResolver, anime_id: str, servers: List[Dict[str, Any]], selected_server: Dict[str, Any]
) -> Optional[str]:
    selected_lang = selected_server.get("lang")
    selected_lang_code = selected_server.get("lang_code", "")
    stream_candidates = [selected_server] + [
        s for s in servers if s.get("lang_code") == selected_lang_code and s.get("id") != selected_server.get("id")
    ] + [
        s for s in servers if s.get("lang") == selected_lang and s.get("lang_code") != selected_lang_code and s.get("id") != selected_server.get("id")
    ]
    selected_lang_name = selected_server.get("language", selected_lang or "audio")
    for candidate in stream_candidates:
        print(f"{C_CYAN}Extracting 1080p HLS stream from {candidate.get('name')}...{C_RESET}")
        try:
            resolved = await kyoto.resolve_stream(anime_id, candidate.get("id"))
            if resolved.get("url"):
                return resolved["url"]
        except Exception as e:
            print(f"{C_YELLOW}Server failed, trying another {selected_lang_name} server: {e}{C_RESET}")
    return None


async def cmd_terminal(
    query: Optional[str] = None,
    dub_pref: Optional[bool] = None,
    continue_last: bool = False,
    download: bool = False,
    ep_num: Optional[int] = None,
    player_override: Optional[str] = None,
):
    anilab = AnilabClient()
    kyoto = KyotoResolver()
    resume_position = 0.0

    if continue_last:
        resolved = await _resolve_continue_watching(kyoto)
        if not resolved:
            return
        anime_id, anime_title, anime_poster, episodes, cur_idx, resume_position = resolved
    else:
        anime = await _select_anime_interactive(anilab, query)
        if not anime:
            return
        anime_id = str(anime.get("id"))
        anime_title = anime.get("title") or f"Anime {anime_id}"
        anime_poster = anime.get("poster", "")
        print(f"\n{C_GREEN}Selected: {C_BOLD}{anime_title}{C_RESET}")
        print(f"{C_CYAN}Fetching episode list...{C_RESET}")
        episodes = await kyoto.get_episodes(anime_id)
        if not episodes:
            print(f"{C_RED}No episodes available for this title.{C_RESET}")
            return

        prog_map = await db.get_anime_progress(anime_id)
        ep_options = _format_episode_options(episodes, prog_map)

        if download:
            await _run_batch_download(kyoto, anime_id, anime_title, episodes, ep_options, ep_num, dub_pref)
            return

        if ep_num is not None:
            cur_idx = _find_episode_index(episodes, ep_num)
        else:
            ep_idx = fzf_select(ep_options, prompt=f"Select Episode (1-{len(episodes)}) > ")
            if ep_idx is None:
                return
            cur_idx = ep_idx

        p = prog_map.get(str(episodes[cur_idx].get("id")))
        if p:
            pos, dur = float(p.get("position", 0.0)), float(p.get("duration", 0.0))
            if pos > 10 and (dur == 0 or (pos / dur) < 0.90):
                resume_position = pos
                print(f"{C_GOLD}▶ Saved progress found: resuming at {int(resume_position // 60):02d}:{int(resume_position % 60):02d}{C_RESET}")

    active_dub_pref = dub_pref
    while cur_idx < len(episodes):
        episode = episodes[cur_idx]
        ep_id = str(episode.get("id"))
        cur_ep_num = str(episode.get("num", cur_idx + 1))
        ep_name = episode.get("name") or f"Episode {cur_ep_num}"
        print(f"\n{C_GREEN}{C_BOLD}Selected: #{cur_ep_num} - {ep_name}{C_RESET}")

        ep_number_match = re.search(r"\d+", cur_ep_num)
        aniskip_task = asyncio.create_task(
            aniskip.get_skip_times(anime_title, int(ep_number_match.group(0)) if ep_number_match else 1)
        )

        print(f"{C_CYAN}Resolving available stream servers...{C_RESET}")
        servers = await kyoto.get_servers(anime_id, ep_id)
        if not servers:
            print(f"{C_RED}No servers found for this episode.{C_RESET}")
            return

        selected_server, active_dub_pref = _select_episode_server(servers, active_dub_pref)
        stream_url = await _resolve_stream_candidate(kyoto, anime_id, servers, selected_server)
        if not stream_url:
            print(f"{C_RED}Failed to resolve video stream.{C_RESET}")
            return

        try:
            skip_data = await aniskip_task
        except Exception as exc:
            logger.debug("AniSkip task failed: %s", exc)
            skip_data = {}

        import player
        final_pos, final_dur = player.play_stream(
            stream_url=stream_url,
            anime_title=anime_title,
            ep_num=cur_ep_num,
            anime_id=anime_id,
            ep_id=ep_id,
            resume_position=resume_position,
            skip_data=skip_data,
            player_override=player_override,
        )

        ep_num = cur_ep_num

        # Save actual watch progress to SQLite
        if final_pos > 5 and final_dur > 0:
            await db.save_progress(
                anime_id=anime_id,
                ep_id=ep_id,
                position=final_pos,
                duration=final_dur,
                anime_title=anime_title,
                anime_poster=anime_poster,
                ep_num=ep_num,
                ep_name=ep_name
            )
            mins = int(final_pos // 60)
            secs = int(final_pos % 60)
            print(f"\n{C_GREEN}✓ Saved watch progress: Episode {ep_num} at {mins:02d}:{secs:02d}{C_RESET}")

        # Auto-play next episode check
        is_completed = (final_dur > 0 and (final_pos / final_dur) >= 0.90) or (final_pos >= 1200 and (final_dur - final_pos) <= 60)
        if is_completed and cur_idx + 1 < len(episodes):
            cur_idx += 1
            resume_position = 0.0
            next_num = episodes[cur_idx].get("num", cur_idx + 1)
            print(f"\n{C_GOLD}{C_BOLD}▶ Episode {ep_num} finished! Autoplaying Episode {next_num} in 2s (Press Ctrl+C to stop)...{C_RESET}")
            try:
                await asyncio.sleep(2)
            except (asyncio.CancelledError, KeyboardInterrupt):
                break
        else:
            break

# -----------------------------------------------------------------------------
# -----------------------------------------------------------------------------
# Help & Shortcuts Guide
# -----------------------------------------------------------------------------
def show_help():
    banner()
    w = 78
    sep = "─" * (w - 2)
    print(f"{C_ORANGE}╭{sep}╮{C_RESET}")
    print(f"{C_ORANGE}│{C_BOLD}{'  ⚡ ANIME-CLI COMMANDS & SHORTCUTS GUIDE':<{w-2}}{C_RESET}{C_ORANGE}│{C_RESET}")
    print(f"{C_ORANGE}├{sep}┤{C_RESET}")
    
    def row(col1, col2):
        print(f"{C_ORANGE}│{C_RESET} {C_GOLD}{col1:<32}{C_RESET} {C_RESET}{col2:<41}{C_RESET} {C_ORANGE}│{C_RESET}")

    def header(title):
        print(f"{C_ORANGE}├{sep}┤{C_RESET}")
        print(f"{C_ORANGE}│{C_CYAN}{C_BOLD}  {title:<{w-4}}{C_RESET}{C_ORANGE}│{C_RESET}")
        print(f"{C_ORANGE}├{sep}┤{C_RESET}")

    header("COMMAND-LINE SYNTAX & USAGE")
    row("anime-cli", "Open interactive navigation dashboard")
    row("anime-cli <title>", "Search & stream immediately in MPV")
    row("anime-cli -s, --sync", "P2P mobile sync & runner init QR code")
    row("anime-cli --build-apk", "Compile Android APK & optional install")
    row("anime-cli -c, --continue", "Resume last watched episode")
    row("anime-cli -B, --binge", "Launch Binge Roulette mood selector")
    row("anime-cli --today, --schedule", "View today's live anime release radar")
    row("anime-cli -o, --download [title]", "Batch download 1080p MP4 via FFmpeg")
    row("anime-cli --config-player", "Select preferred player (MPV, VLC, Termux, etc.)")
    row("anime-cli --player <name>", "Override player (mpv, vlc, mpv-android, etc.)")
    row("anime-cli --clear-data", "Clear all saved history, progress & cache")
    row("anime-cli -d, --dub", "Prefer English Dub audio servers")
    row("anime-cli --sub", "Prefer Japanese Sub audio servers")
    row("anime-cli help, -h", "Display this interactive help manual")

    header("MPV PLAYER KEYBOARD SHORTCUTS")
    row("Space  or  p", "Play / Pause playback")
    row("→  /  ←", "Seek forward / backward 5 seconds")
    row("Shift+→  /  Shift+←", "Seek forward / backward 60 seconds")
    row("↑  /  ↓", "Seek forward / backward 60 seconds")
    row("9  /  0", "Decrease / Increase volume")
    row("m", "Toggle audio mute")
    row("f", "Toggle fullscreen")
    row("j", "Cycle available audio tracks (Sub/Dub)")
    row("v", "Toggle subtitle track visibility")
    row("q", "Quit player & save resume progress")
    row(">  /  <", "Next / Previous playlist episode")

    header("SHINSEI ANDROID APP GESTURES & CONTROLS")
    row("Center [⏪10] [▶/❚❚] [10⏩]", "Playback control & instant 10s skip")
    row("Top Bar [⏭ Next]", "Beside settings, jump to next episode")
    row("Double-Tap Left / Right", "Curved ±10s ripple seek")
    row("Vertical Drag Left / Right", "Swipe for Brightness / Volume")
    row("⚡ Skip Intro / Outro Pill", "Instant AniSkip opening & ending jump")
    row("Pinch to Fill", "Toggle 16:9 widescreen crop")

    print(f"{C_ORANGE}╰{sep}╯{C_RESET}")
    print()

# -----------------------------------------------------------------------------
# Main Interactive Menu
# -----------------------------------------------------------------------------
def _wait_menu_return() -> bool:
    try:
        input(f"\n{C_ORANGE}Press Enter to return to menu...{C_RESET}")
        return True
    except (KeyboardInterrupt, EOFError):
        return False


async def _run_binge_menu() -> None:
    from anilab.binge import run_binge_match
    title = await run_binge_match()
    if title:
        await cmd_terminal(query=title, ep_num=1)


async def _run_schedule_menu() -> None:
    from anilab.schedule import run_schedule_radar
    res = await run_schedule_radar()
    if res:
        title, ep = res
        await cmd_terminal(query=title, ep_num=ep)


async def interactive_menu():
    menu_options = [
        "🔍 Search & Watch Anime",
        "⚡ P2P Mobile Sync & Init (QR code for Shinsei App) [-s]",
        "📱 Build Shinsei Android APK (--build-apk)",
        "🔄 Check & Install Updates (--update)",
        "🎲 Binge Roulette (Quick 3-Question Match)",
        "📅 Today's Airing Radar (Live Release Schedule)",
        "▶ Continue Watching (Resume last episode)",
        "📥 Download Episode (1080p MP4 via FFmpeg)",
        "🎬 Configure Video Player (--config-player)",
        "🗑️ Clear All Saved Data (--clear-data)",
        "❓ Help & Shortcuts Guide",
        "❌ Exit",
    ]
    async_actions = {
        0: lambda: cmd_terminal(),
        4: _run_binge_menu,
        5: _run_schedule_menu,
        6: lambda: cmd_terminal(continue_last=True),
        7: lambda: cmd_terminal(download=True),
    }
    sync_exit_actions = {1: cmd_sync, 2: cmd_build_apk, 3: cmd_update}

    while True:
        banner()
        sel = fzf_select(menu_options, prompt="Choose an action > ")
        if sel in async_actions:
            await async_actions[sel]()
            break
        if sel in sync_exit_actions:
            sync_exit_actions[sel]()
            break
        if sel == 8:
            import player
            player.choose_player_interactive()
        elif sel == 9:
            cmd_clear_data()
        elif sel == 10:
            show_help()
        else:
            print("Goodbye!")
            break
        if not _wait_menu_return():
            break

# -----------------------------------------------------------------------------
# Main CLI Dispatcher
# -----------------------------------------------------------------------------
def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("help", "--help", "-h"):
        show_help()
        sys.exit(0)

    import argparse
    parser = argparse.ArgumentParser(
        prog="anime-cli",
        description="⚡ anime-cli: High-Performance Anime Streaming & Mobile Sync CLI",
        formatter_class=argparse.RawTextHelpFormatter,
        add_help=False
    )
    parser.add_argument("-h", "--help", action="store_true", help="Show help and shortcuts guide")
    parser.add_argument("-v", "--version", action="version", version=f"anime-cli {APP_VERSION}")
    parser.add_argument("-u", "--update", dest="update", action="store_true", help="Check for and install latest updates for anime-cli & anime-lite")
    
    # Simple flags
    parser.add_argument("query", nargs="?", default=None, help="Anime title to search & watch immediately")
    parser.add_argument("-s", "--sync", dest="sync", action="store_true", help="Start P2P sync server & QR code for Shinsei Mobile App")
    parser.add_argument("--build-apk", dest="build_apk", action="store_true", help="Build Shinsei Android APK using Gradle")
    parser.add_argument("--release", dest="release", action="store_true", default=True, help="Build release APK (default: true)")
    parser.add_argument("--debug", dest="debug", action="store_true", help="Build debug APK instead of release APK")
    parser.add_argument("--install", dest="install", action="store_true", help="Automatically install APK to connected phone via ADB after build")
    parser.add_argument("-i", "--init", dest="init", action="store_true", help="Start runner initialization server hosting provider.bundle.js")
    parser.add_argument("-c", "--continue", dest="continue_last", action="store_true", help="Resume last watched anime episode")
    parser.add_argument("-B", "--binge", action="store_true", help="Launch interactive 3-question Binge Roulette")
    parser.add_argument("--today", "--schedule", dest="today", action="store_true", help="View today's live anime release radar")
    parser.add_argument("-d", "--dub", action="store_true", help="Prefer English Dub audio")
    parser.add_argument("--sub", action="store_true", help="Prefer Japanese Sub audio")
    parser.add_argument("-o", "--download", action="store_true", help="Download episode in 1080p MP4 via FFmpeg")
    parser.add_argument("--clear-data", "--clear", dest="clear_data", action="store_true", help="Clear all saved watch progress, history, watchlist, and cache for anime-cli & anime-lite")
    parser.add_argument("-y", "--yes", dest="assume_yes", action="store_true", help="Automatic yes to confirmation prompts (e.g. for --clear-data)")
    parser.add_argument("--player", type=str, default=None, help="Preferred player override (mpv, vlc, mpv-android, just-player, etc.)")
    parser.add_argument("--config-player", dest="config_player", action="store_true", help="Interactively choose preferred video player")
    parser.add_argument("-p", "--port", type=int, default=8088, help="Server port (default: 8088)")
    parser.add_argument("--server", action="store_true", help="Run headless background streaming server")
    parser.add_argument("--no-sleep", "--keep-awake", dest="keep_awake", action="store_true", default=True, help="Prevent PC from sleeping or suspending while server is running (default: enabled)")
    parser.add_argument("--allow-sleep", dest="keep_awake", action="store_false", help="Allow PC to enter sleep/suspend while server is running")
    parser.add_argument("-b", "--browser", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--share", action="store_true", help=argparse.SUPPRESS)

    args, unknown = parser.parse_known_args()

    # Reconstruct query if user typed: anime-cli jujutsu kaisen (without quotes)
    if not args.query and unknown:
        args.query = " ".join(unknown).strip()

    dub_pref = None
    if args.dub:
        dub_pref = True
    elif args.sub:
        dub_pref = False

    # Handle 'download' or 'dl' command prefix
    if args.query and (args.query == "download" or args.query.startswith("download ") or args.query == "dl" or args.query.startswith("dl ")):
        args.download = True
        parts = args.query.split(maxsplit=1)
        args.query = parts[1] if len(parts) > 1 else None

    # Browser deprecated notice
    if args.browser or args.share:
        print(f"\n{C_GOLD}Note: The web browser has been superseded by the native Android app.{C_RESET}")
        print(f"{C_CYAN}Starting P2P sync & initialization server (anime-cli -s) for your phone...{C_RESET}\n")
        cmd_sync(port=args.port)
        return

    # Dispatch based on simple flags
    if args.config_player or (args.query in ("player", "config-player", "--config-player")):
        import player
        player.choose_player_interactive()
    elif args.init or (args.query in ("init", "initialize")):
        cmd_init(port=args.port)
    elif args.sync or (args.query in ("sync", "-s")):
        cmd_sync(port=args.port)
    elif args.build_apk or (args.query in ("build-apk", "build", "apk")):
        cmd_build_apk(release=not args.debug, install=args.install)
    elif args.update or (args.query in ("update", "upgrade", "--update")):
        cmd_update()
    elif args.clear_data or (args.query in ("clear-data", "clear", "--clear-data", "--clear")):
        cmd_clear_data(force=args.assume_yes)
    elif args.server or args.query in ("server", "serve", "stream"):
        cmd_stream(port=args.port, keep_awake=args.keep_awake)
    elif args.binge or (args.query == "binge"):
        from anilab.binge import run_binge_match
        async def _run_binge():
            title = await run_binge_match(dub_pref=dub_pref)
            if title:
                await cmd_terminal(query=title, dub_pref=dub_pref, download=args.download, ep_num=1, player_override=args.player)
        asyncio.run(_run_binge())
    elif args.today or (args.query in ("today", "schedule")):
        from anilab.schedule import run_schedule_radar
        async def _run_today():
            res = await run_schedule_radar(dub_pref=dub_pref)
            if res:
                title, ep = res
                await cmd_terminal(query=title, dub_pref=dub_pref, download=args.download, ep_num=ep, player_override=args.player)
        asyncio.run(_run_today())
    elif args.continue_last:
        asyncio.run(cmd_terminal(continue_last=True, dub_pref=dub_pref, download=args.download, player_override=args.player))
    elif args.download and not args.query:
        asyncio.run(cmd_terminal(download=True, dub_pref=dub_pref, player_override=args.player))
    elif args.query:
        asyncio.run(cmd_terminal(query=args.query, dub_pref=dub_pref, download=args.download, player_override=args.player))
    else:
        # No arguments: launch interactive menu
        asyncio.run(interactive_menu())

if __name__ == "__main__":
    main()
