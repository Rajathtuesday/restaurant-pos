#!/usr/bin/env python3
"""
Rasova Print Agent
==================
The program on the restaurant's counter PC that gets Rasova's bills and KOTs
onto its thermal printers. It does two jobs in one process:

  the print queue   every bill and KOT waits in Rasova's print queue; the
                    agent collects this restaurant's (it proves which with
                    the outlet's print key) and sends each to its printer
  the local bridge  a WebSocket on this PC for the pages that talk to it
                    directly: Find printers, a USB printer

No Java. No certificates. No third-party dependencies beyond what Rasova already uses.

Usage:
    python rasova_agent.py --server https://spice.rasova.net --key <print key> --install
        Set up this PC for the restaurant: saves the address and key, starts
        the agent at every Windows sign-in (with a watchdog that restarts it),
        and starts it now. Setup, Printers, The counter PC gives the exact
        line, or a file that runs it for you.
    python rasova_agent.py              # run the agent (what the sign-in start runs)
    python rasova_agent.py --install    # sign-in start for the local bridge only
    python rasova_agent.py --uninstall  # remove the sign-in start and the saved key

The browser connects to: ws://localhost:8765 (RASOVA_AGENT_PORT sets another port)

Protocol (JSON over WebSocket):
  Browser -> Agent:
    {"type": "ping"}
    {"type": "list_printers"}
    {"type": "print", "printer": "BillTouch ZY306", "lines": [...ESC/POS strings...]}
    {"type": "print", "network_host": "192.168.1.101", "network_port": 9100, "lines": [...], "outlet_id": "my-outlet"}
    {"type": "discover_network_printers"}
    {"type": "save_printer_config", "outlet_id": "my-outlet", "usb_name": "...", "network_ip": "...", "network_port": 9100}
    {"type": "get_config"}

  Agent -> Browser:
    {"type": "pong", "version": "1.1.0"}
    {"type": "printers", "list": ["BillTouch ZY306", ...]}
    {"type": "ok", "message": "Printed"}
    {"type": "error", "message": "Printer offline"}
    {"type": "network_printers", "list": [{"ip": "192.168.1.101", "port": 9100, "responded_ms": 45}, ...]}
    {"type": "config", "data": {...}}
"""

import asyncio
import json
import logging
import logging.handlers
import sys
import os
import re
import socket
import subprocess
import time
from datetime import datetime
from typing import Optional

HOST = "127.0.0.1"
PORT = int(os.environ.get("RASOVA_AGENT_PORT") or 8765)
VERSION = "1.3.0"

IS_WINDOWS = sys.platform == "win32"

# ── Config paths ──────────────────────────────────────────────────────────────

def _config_dir() -> str:
    if IS_WINDOWS:
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    else:
        base = os.path.expanduser("~")
        return os.path.join(base, ".rasova")
    return os.path.join(base, "Rasova")

CONFIG_DIR = _config_dir()
CONFIG_PATH = os.path.join(CONFIG_DIR, "agent_config.json")

# ── Logging ───────────────────────────────────────────────────────────────────
# Log to file always (agent may run hidden with no console window)
# Log to console only when running interactively

def _setup_logging():
    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    _log = logging.getLogger("rasova.agent")
    _log.setLevel(logging.INFO)

    # Console handler (only useful when window is visible)
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    _log.addHandler(ch)

    # File handler -- always active, even when running hidden
    os.makedirs(CONFIG_DIR, exist_ok=True)
    log_path = os.path.join(CONFIG_DIR, "agent.log")
    fh = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    _log.addHandler(fh)

    return _log, log_path

logger, LOG_PATH = _setup_logging()

# ── Windows printer access ────────────────────────────────────────────────────
_win32print = None
if IS_WINDOWS:
    try:
        import win32print as _win32print
        logger.info("Windows printing available via win32print")
    except ImportError:
        logger.warning("pywin32 not installed -- run: pip install pywin32")


# ── Config persistence ────────────────────────────────────────────────────────

def _config_path() -> str:
    """Read at each use, so a test (or a future setting) can move CONFIG_DIR."""
    return os.path.join(CONFIG_DIR, "agent_config.json")


def _load_config() -> dict:
    """Load agent config from disk. Returns empty config if file missing or corrupt."""
    path = _config_path()
    if not os.path.exists(path):
        return {"version": 1, "printers": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or "printers" not in data:
            return {"version": 1, "printers": {}}
        return data
    except Exception as e:
        logger.warning("Could not load config from %s: %s", path, e)
        return {"version": 1, "printers": {}}


def _save_config(config: dict) -> bool:
    """Persist config to disk. Returns True on success."""
    path = _config_path()
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp_path = path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        os.replace(tmp_path, path)
        return True
    except Exception as e:
        logger.error("Could not save config to %s: %s", path, e)
        return False


def _update_last_seen(config: dict, outlet_id: str, ip: str) -> dict:
    """Update last_seen_ip and last_seen timestamp for an outlet in config."""
    if not outlet_id:
        return config
    printers = config.setdefault("printers", {})
    entry = printers.setdefault(outlet_id, {})
    entry["last_seen_ip"] = ip
    entry["last_seen"] = datetime.now().isoformat(timespec="seconds")
    return config


# ── This restaurant's print queue: the address and key, saved by --install ───
# Before 1.3.0 they were only ever on the command line, and the Windows
# sign-in start ran the agent with no arguments: a counter PC set up with
# --install ran the local bridge only and never collected a queued bill or
# KOT (28 Nov 2026).

_KEY_SHAPE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SERVER_SHAPE = re.compile(r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$")


def usable_target(server, key):
    """(server, key) when both look right, else None: a typed address with a
    path or a space, or a key that is not one, is never saved."""
    if not isinstance(server, str) or not isinstance(key, str):
        return None
    server = server.strip().rstrip("/")
    key = key.strip()
    if _SERVER_SHAPE.match(server) and _KEY_SHAPE.match(key):
        return server, key
    return None


def queue_target(config: dict):
    """The (server, key) this PC collects prints for, from its config, or None."""
    return usable_target(config.get("server"), config.get("key"))


def remember_queue_target(server: str, key: str) -> bool:
    """Save the address and key for every later start (the sign-in start
    runs the agent with no arguments)."""
    config = _load_config()
    config["server"], config["key"] = server, key
    return _save_config(config)


def forget_queue_target() -> None:
    """--uninstall: this PC no longer prints for the restaurant, so the key
    (a secret: it lets a computer collect the restaurant's bills) goes too."""
    config = _load_config()
    if "server" in config or "key" in config:
        config.pop("server", None)
        config.pop("key", None)
        _save_config(config)


# Global config loaded at startup
_agent_config: dict = {}


# ── MAC → IP resolution via ARP ──────────────────────────────────────────────

def _normalise_mac(mac: str) -> str:
    """Normalise any MAC format to lowercase colon-separated: aa:bb:cc:dd:ee:ff"""
    digits = mac.replace(":", "").replace("-", "").replace(".", "").lower()
    return ":".join(digits[i:i+2] for i in range(0, 12, 2))


def resolve_mac_to_ip(mac: str) -> Optional[str]:
    """
    Parse the OS ARP table to find the current IP for a given MAC address.
    Works on Windows, Linux, and macOS without any extra dependencies.
    Returns the IP string or None if not found.
    """
    if not mac:
        return None

    target = _normalise_mac(mac)

    try:
        if IS_WINDOWS:
            result = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=5)
        else:
            result = subprocess.run(["arp", "-n"], capture_output=True, text=True, timeout=5)
        output = result.stdout
    except Exception as e:
        logger.warning("ARP lookup failed: %s", e)
        return None

    import re
    # Match lines like: 192.168.1.5   00-1b-44-11-3a-b7   dynamic
    #               or: 192.168.1.5   00:1b:44:11:3a:b7   (Linux)
    for line in output.splitlines():
        # Extract any MAC-like token on the line
        macs_on_line = re.findall(r"([0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2})", line)
        for found_mac in macs_on_line:
            if _normalise_mac(found_mac) == target:
                # Extract the IP from the same line (first IPv4 address)
                ip_match = re.search(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", line)
                if ip_match:
                    ip = ip_match.group(1)
                    logger.info("ARP resolved MAC %s → %s", target, ip)
                    return ip

    logger.info("ARP: MAC %s not found in table (printer may be offline or ARP cache stale)", target)
    return None


# ── Network printer discovery ─────────────────────────────────────────────────

def _get_local_subnet() -> Optional[str]:
    """
    Detect the machine's primary LAN IP and return the /24 subnet prefix.
    E.g. if IP is 192.168.1.42, returns "192.168.1".
    Returns None if no non-loopback IP found.
    """
    try:
        # Connect to a public IP (doesn't actually send data) to find the
        # outbound interface's local address.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        parts = ip.split(".")
        if len(parts) == 4 and not ip.startswith("127."):
            return ".".join(parts[:3])
    except Exception as e:
        logger.warning("Could not detect local subnet: %s", e)
    return None


async def _probe_port(ip: str, port: int, timeout: float) -> Optional[dict]:
    """
    Try to open a TCP connection to ip:port within `timeout` seconds.
    Returns a result dict on success, None on failure.
    """
    start = time.monotonic()
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port),
            timeout=timeout,
        )
        elapsed_ms = int((time.monotonic() - start) * 1000)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return {"ip": ip, "port": port, "responded_ms": elapsed_ms}
    except Exception:
        return None


async def discover_network_printers(port: int = 9100, timeout: float = 0.5) -> list:
    """
    Scan all 254 hosts on the local /24 subnet for open port 9100.
    Returns list of dicts: [{"ip": "...", "port": 9100, "responded_ms": 45}, ...]
    Completes in ~timeout seconds wall-clock time via asyncio.gather.
    """
    subnet = _get_local_subnet()
    if not subnet:
        logger.warning("Network discovery: could not detect local subnet")
        return []

    logger.info("Scanning %s.1-%s.254 port %d ...", subnet, subnet, port)
    tasks = [
        _probe_port(f"{subnet}.{i}", port, timeout)
        for i in range(1, 255)
    ]
    results = await asyncio.gather(*tasks)
    found = [r for r in results if r is not None]
    found.sort(key=lambda x: x["responded_ms"])
    logger.info("Network discovery found %d printer(s): %s",
                len(found), [r["ip"] for r in found])
    return found


# ── Auto-start install / uninstall ───────────────────────────────────────────

def _startup_dir() -> str:
    return os.path.join(
        os.environ.get("APPDATA", ""),
        r"Microsoft\Windows\Start Menu\Programs\Startup",
    )

def _vbs_path() -> str:
    return os.path.join(_startup_dir(), "RasovaPrintAgent.vbs")

def _watchdog_bat_path() -> str:
    return os.path.join(CONFIG_DIR, "RasovaAgentWatchdog.bat")


def install_autostart_termux():
    """
    Set up Rasova Agent to auto-start on Android via Termux:Boot.
    Requires the Termux:Boot app to be installed from F-Droid.
    """
    boot_dir = os.path.expanduser("~/.termux/boot")
    os.makedirs(boot_dir, exist_ok=True)

    agent_path = os.path.abspath(__file__)
    boot_script = os.path.join(boot_dir, "rasova_agent.sh")

    script = (
        "#!/data/data/com.termux/files/usr/bin/sh\n"
        "# Auto-generated by rasova_agent.py --install\n"
        "# Starts Rasova Print Agent on Termux boot\n"
        f"cd {os.path.dirname(agent_path)}\n"
        f"nohup python {agent_path} >> {CONFIG_DIR}/agent.log 2>&1 &\n"
    )

    with open(boot_script, "w", encoding="utf-8") as f:
        f.write(script)
    os.chmod(boot_script, 0o755)

    print("Termux auto-start installed.")
    print(f"  Boot script: {boot_script}")
    print(f"  Logs:        {CONFIG_DIR}/agent.log")
    print()
    print("  IMPORTANT: Install Termux:Boot from F-Droid,")
    print("  then open it once to enable boot trigger.")
    print()
    print("  To start now:  python rasova_agent.py")
    print("  To remove:     python rasova_agent.py --uninstall")


def _stop_running_agents() -> None:
    """Stop the watchdog and any agent running now, except this process.

    An agent already running (an older one, from the last install) holds the
    local bridge's port, so the new one could not open it, and it would not
    collect the queue either. Best effort: a failure here never fails the
    install or the uninstall. PowerShell's process list first (wmic is gone
    from Windows 11 24H2), wmic for an older Windows; each leaves itself out,
    since its own command line carries the name it looks for."""
    me = os.getpid()
    ps = (
        "Get-CimInstance Win32_Process | Where-Object { "
        "($_.CommandLine -like '*RasovaAgentWatchdog.bat*' -or $_.CommandLine -like '*rasova_agent.py*') "
        f"-and $_.ProcessId -ne {me} -and $_.ProcessId -ne $PID }} | "
        "ForEach-Object { Invoke-CimMethod -InputObject $_ -MethodName Terminate | Out-Null }"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, check=False, timeout=20)
    except Exception:
        pass
    for pattern in ("%RasovaAgentWatchdog.bat%", "%rasova_agent.py%"):
        try:
            subprocess.run(
                ["wmic", "process", "where",
                 f"CommandLine like '{pattern}' and ProcessId != {me} and Name != 'WMIC.exe'",
                 "call", "terminate"],
                capture_output=True, check=False, timeout=10,
            )
        except Exception:
            pass


def _start_now(vbs_file: str) -> bool:
    """Start the agent the way a sign-in will (the launcher, hidden), so a
    PC set up this minute prints this minute, not after the next sign-in."""
    try:
        subprocess.Popen(["wscript.exe", vbs_file], close_fds=True)
        return True
    except Exception as e:
        print(f"  Could not start it now ({e}): it starts at the next Windows sign-in.")
        return False


def install_autostart(target=None, start_now=False):
    """
    Drop a VBS launcher into the Windows Startup folder.
    Runs silently (no console window) every time the user logs in.
    No admin rights required.
    Also pip-installs required dependencies.

    target, (server, key): this restaurant's print queue, saved in the
    config first, so every sign-in start collects its prints. start_now:
    stop any agent running and start the new one at once (the command line
    and the downloaded setup do; the tests do not).
    """
    if not IS_WINDOWS:
        # Android/Termux path
        if "com.termux" in os.environ.get("PREFIX", "") or os.path.isdir("/data/data/com.termux"):
            install_autostart_termux()
            sys.exit(0)
        print("Auto-start via Startup folder is Windows-only.")
        print("On Mac: add to Login Items in System Settings.")
        print("On Android (Termux): python rasova_agent.py --install-termux")
        sys.exit(0)

    if target is not None:
        if not remember_queue_target(*target):
            print(f"  Could not save the restaurant's address and key in {_config_path()}.")
            sys.exit(1)
        print(f"  This PC prints for {target[0]} (saved in {_config_path()}).")

    # Step 1: Install dependencies
    print("Installing dependencies...")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "websockets", "pywin32"],
        check=False,
    )
    print("  Dependencies installed (websockets, pywin32).")

    # Step 2: Write a watchdog .bat that restarts the agent if it ever dies,
    # then a VBS launcher that starts the watchdog (not the agent directly).
    #
    # Without this, a laptop running the agent has no crash recovery at all --
    # the process only comes back the next time someone logs in or reboots.
    # The Android/Termux path has always had this (a shell loop restarted by
    # Termux:Boot); this brings the same guarantee to the machine that's
    # actually most likely to run this agent -- an unattended Windows laptop
    # wired to every printer in the restaurant.
    agent_path = os.path.abspath(__file__)

    # Prefer pythonw.exe -- runs with no console window
    python_exe = sys.executable
    pythonw = python_exe.replace("python.exe", "pythonw.exe")
    if os.path.exists(pythonw):
        python_exe = pythonw

    watchdog_bat = _watchdog_bat_path()
    bat_contents = (
        "@echo off\n"
        ":: Auto-generated by rasova_agent.py --install\n"
        ":: Restarts the Rasova Print Agent if it ever exits (crash, kill,\n"
        ":: printer driver hang, etc.) instead of staying down until next login.\n"
        ":loop\n"
        f'"{python_exe}" "{agent_path}"\n'
        "timeout /t 3 /nobreak >nul\n"
        "goto loop\n"
    )
    try:
        with open(watchdog_bat, "w", encoding="utf-8") as f:
            f.write(bat_contents)
    except Exception as e:
        print(f"  Failed to write watchdog script: {e}")
        sys.exit(1)

    # VBS launches the watchdog silently (window style 0 = hidden); the
    # watchdog itself launches the agent and loops forever.
    vbs = (
        f'CreateObject("Wscript.Shell").Run '
        f'"""{watchdog_bat}""", 0, False\n'
    )

    vbs_file = _vbs_path()
    try:
        with open(vbs_file, "w", encoding="utf-8") as f:
            f.write(vbs)
        print("  Auto-start installed with crash-restart watchdog.")
        print("  Rasova Agent will start silently at every Windows login,")
        print("  and restart automatically within 3s if it ever crashes.")
        print(f"  Launcher: {vbs_file}")
        print(f"  Watchdog: {watchdog_bat}")
        print(f"  Logs:     {LOG_PATH}")
        print()
        print("  To check it: open Setup, Printers. The counter PC card says")
        print("  'Collecting prints now' within a minute.")
        print("  To remove auto-start:   python rasova_agent.py --uninstall")
    except Exception as e:
        print(f"  Failed to write startup file: {e}")
        print("  Try running as Administrator or manually copy to:")
        print(f"  {_startup_dir()}")
        sys.exit(1)

    if start_now:
        _stop_running_agents()
        if _start_now(vbs_file):
            print("  Started: it is running now.")


def uninstall_autostart():
    """Remove auto-start launcher (Windows VBS or Termux boot script), and
    the restaurant's saved address and key."""
    forget_queue_target()
    if IS_WINDOWS:
        vbs_file = _vbs_path()
        watchdog_bat = _watchdog_bat_path()
        removed_any = False

        if os.path.exists(vbs_file):
            os.remove(vbs_file)
            removed_any = True
        if os.path.exists(watchdog_bat):
            os.remove(watchdog_bat)
            removed_any = True

        if removed_any:
            print("  Auto-start removed. Rasova Agent will no longer start at login.")
        else:
            print("  Auto-start was not installed (nothing to remove).")

        # Best-effort: stop the watchdog loop + agent if they're running RIGHT
        # NOW, so uninstall takes effect immediately instead of "next reboot".
        # A courtesy, not the actual fix above (deleting the files): a failure
        # here must never look like uninstall failed.
        _stop_running_agents()
    else:
        boot_script = os.path.expanduser("~/.termux/boot/rasova_agent.sh")
        if os.path.exists(boot_script):
            os.remove(boot_script)
            print("  Termux auto-start removed.")
        else:
            print("  Auto-start was not installed (nothing to remove).")


# ── Printer utilities ─────────────────────────────────────────────────────────

def list_windows_printers() -> list:
    if not _win32print:
        return []
    try:
        printers = _win32print.EnumPrinters(
            _win32print.PRINTER_ENUM_LOCAL | _win32print.PRINTER_ENUM_CONNECTIONS
        )
        return [p[2] for p in printers]
    except Exception as e:
        logger.error("Could not list printers: %s", e)
        return []


def find_printer(name: str) -> Optional[str]:
    all_printers = list_windows_printers()
    name_lower = name.lower()
    for p in all_printers:
        if p.lower() == name_lower:
            return p
    for p in all_printers:
        if name_lower in p.lower():
            return p
    return None


def print_raw_windows(printer_name: str, data: bytes, retries: int = 3) -> tuple:
    if not _win32print:
        return False, "pywin32 not installed -- run: pip install pywin32"

    exact_name = find_printer(printer_name)
    if not exact_name:
        available = list_windows_printers()
        msg = f"Printer '{printer_name}' not found. Available: {', '.join(available) or 'none'}"
        return False, msg

    for attempt in range(retries):
        try:
            h = _win32print.OpenPrinter(exact_name)
            try:
                _win32print.StartDocPrinter(h, 1, ("Rasova Receipt", None, "RAW"))
                _win32print.StartPagePrinter(h)
                _win32print.WritePrinter(h, data)
                _win32print.EndPagePrinter(h)
                _win32print.EndDocPrinter(h)
            finally:
                _win32print.ClosePrinter(h)
            logger.info("Printed %d bytes to '%s'", len(data), exact_name)
            return True, f"Printed to {exact_name}"
        except Exception as e:
            logger.warning("Print attempt %d/%d failed: %s", attempt + 1, retries, e)
            if attempt < retries - 1:
                time.sleep(1)

    return False, f"Print failed after {retries} attempts -- is printer on and connected?"


def print_raw_network(host: str, port: int, data: bytes) -> tuple:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(10)
            s.connect((host, port))
            s.sendall(data)
        logger.info("Sent %d bytes to %s:%d", len(data), host, port)
        return True, f"Sent to {host}:{port}"
    except Exception as e:
        return False, f"Network print failed ({host}:{port}): {e}"


def decode_lines(lines: list, encoding: str = "cp437") -> bytes:
    result = b""
    for line in lines:
        if isinstance(line, str):
            try:
                result += line.encode(encoding, errors="replace")
            except LookupError:
                result += line.encode("cp437", errors="replace")
        elif isinstance(line, (bytes, bytearray)):
            result += bytes(line)
    return result


# ── Smart network print with re-discovery ─────────────────────────────────────

async def smart_network_print(
    net_host: str,
    net_port: int,
    data: bytes,
    outlet_id: str,
    config: dict,
    printer_mac: str = "",
) -> tuple:
    """
    Try network printing with progressive fallback:
    1. Provided IP (normal path)
    2. ARP resolution of MAC address (permanent identifier: survives DHCP changes)
    3. Cached last_seen_ip for this outlet
    4. Full subnet scan, try each discovered IP until one works
    Returns (success, message, working_ip_or_None)
    """
    tried = []

    # Level 1: try the provided IP
    if net_host:
        tried.append(net_host)
        success, msg = print_raw_network(net_host, net_port, data)
        if success:
            return True, msg, net_host

    # Level 2: ARP-resolve the MAC address (works even after DHCP change/router reset)
    if printer_mac:
        arp_ip = resolve_mac_to_ip(printer_mac)
        if arp_ip and arp_ip not in tried:
            tried.append(arp_ip)
            logger.info("Trying ARP-resolved IP for MAC %s: %s", printer_mac, arp_ip)
            success, msg = print_raw_network(arp_ip, net_port, data)
            if success:
                return True, f"{msg} (found via MAC address)", arp_ip

    # Level 3: try cached last_seen_ip (if different from already tried)
    cached_ip = None
    if outlet_id:
        outlet_cfg = config.get("printers", {}).get(outlet_id, {})
        cached_ip = outlet_cfg.get("last_seen_ip", "")
    if cached_ip and cached_ip not in tried:
        tried.append(cached_ip)
        logger.info("Trying cached IP for outlet '%s': %s", outlet_id, cached_ip)
        success, msg = print_raw_network(cached_ip, net_port, data)
        if success:
            return True, msg, cached_ip

    # Level 4: full subnet discovery
    logger.info("Network print failed on all known IPs, starting subnet discovery...")
    discovered = await discover_network_printers(port=net_port, timeout=0.5)
    for printer_info in discovered:
        candidate = printer_info["ip"]
        if candidate in tried:
            continue
        tried.append(candidate)
        logger.info("Trying discovered printer at %s", candidate)
        success, msg = print_raw_network(candidate, net_port, data)
        if success:
            return True, f"{msg} (re-discovered after IP change)", candidate

    detail = ", ".join(tried) if tried else "none"
    return False, f"Network print failed. Tried: {detail}", None


# ── WebSocket handler ─────────────────────────────────────────────────────────

async def handle_client(websocket):
    global _agent_config
    client = websocket.remote_address
    logger.info("Browser connected: %s", client)

    try:
        async for raw in websocket:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send(json.dumps({"type": "error", "message": "Invalid JSON"}))
                continue

            msg_type = msg.get("type", "")

            # ── ping ──────────────────────────────────────────────────────────
            if msg_type == "ping":
                await websocket.send(json.dumps({
                    "type": "pong",
                    "version": VERSION,
                    "platform": sys.platform,
                    "win32print": _win32print is not None,
                    "log_path": LOG_PATH,
                }))

            # ── list_printers ─────────────────────────────────────────────────
            elif msg_type == "list_printers":
                printers = list_windows_printers()
                await websocket.send(json.dumps({
                    "type": "printers",
                    "list": printers,
                    "default": _win32print.GetDefaultPrinter() if _win32print else None,
                }))

            # ── discover_network_printers ─────────────────────────────────────
            elif msg_type == "discover_network_printers":
                port = int(msg.get("port", 9100))
                timeout = float(msg.get("timeout", 0.5))
                found = await discover_network_printers(port=port, timeout=timeout)
                await websocket.send(json.dumps({
                    "type": "network_printers",
                    "list": found,
                }))

            # ── save_printer_config ───────────────────────────────────────────
            elif msg_type == "save_printer_config":
                outlet_id = msg.get("outlet_id", "").strip()
                if not outlet_id:
                    await websocket.send(json.dumps({
                        "type": "error",
                        "message": "outlet_id is required for save_printer_config",
                    }))
                    continue

                printers = _agent_config.setdefault("printers", {})
                entry = printers.setdefault(outlet_id, {})
                for field in ("usb_name", "network_ip", "network_port", "last_seen_ip", "last_seen"):
                    if field in msg:
                        entry[field] = msg[field]

                saved = _save_config(_agent_config)
                await websocket.send(json.dumps({
                    "type": "ok" if saved else "error",
                    "message": "Config saved" if saved else "Config save failed (check logs)",
                }))

            # ── get_config ────────────────────────────────────────────────────
            elif msg_type == "get_config":
                await websocket.send(json.dumps({
                    "type": "config",
                    "data": _agent_config,
                    "config_path": _config_path(),
                }))

            # ── print ─────────────────────────────────────────────────────────
            elif msg_type == "print":
                printer     = msg.get("printer", "").strip()
                lines       = msg.get("lines", [])
                net_host    = msg.get("network_host", "").strip()
                net_port    = int(msg.get("network_port", 9100))
                encoding    = msg.get("encoding", "cp437")
                job_id      = msg.get("job_id", "")
                outlet_id   = msg.get("outlet_id", "").strip()
                printer_mac = msg.get("printer_mac", "").strip()

                if not lines:
                    await websocket.send(json.dumps({
                        "type": "error", "job_id": job_id,
                        "message": "No print data provided",
                    }))
                    continue

                data = decode_lines(lines, encoding)
                working_ip = None

                if net_host or printer_mac:
                    # Smart network print with fallback chain (MAC→ARP → cached IP → subnet scan)
                    success, message, working_ip = await smart_network_print(
                        net_host, net_port, data, outlet_id, _agent_config, printer_mac
                    )
                elif printer:
                    success, message = print_raw_windows(printer, data)
                else:
                    success, message = False, "No printer name or network host provided"

                # Save successful IP to config
                if success and working_ip and outlet_id:
                    _update_last_seen(_agent_config, outlet_id, working_ip)
                    _save_config(_agent_config)

                await websocket.send(json.dumps({
                    "type": "ok" if success else "error",
                    "job_id": job_id,
                    "message": message,
                }))

            else:
                await websocket.send(json.dumps({
                    "type": "error",
                    "message": f"Unknown message type: {msg_type}",
                }))

    except Exception as e:
        logger.warning("Client %s disconnected: %s", client, e)
    finally:
        logger.info("Browser disconnected: %s", client)


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    import websockets

    logger.info("=" * 56)
    logger.info("  Rasova Print Agent v%s", VERSION)
    logger.info("  Listening on ws://%s:%d", HOST, PORT)
    logger.info("  Platform: %s | win32print: %s",
                sys.platform, "yes" if _win32print else "no (install pywin32)")
    logger.info("  Log file: %s", LOG_PATH)
    logger.info("  Config:   %s", _config_path())
    if IS_WINDOWS:
        printers = list_windows_printers()
        if printers:
            logger.info("  Printers: %s", ", ".join(printers))
        else:
            logger.warning("  No printers found -- connect BillTouch via USB")
    logger.info("=" * 56)

    async with websockets.serve(
        handle_client, HOST, PORT,
        origins={"https://rasova.net", "https://*.rasova.net"},
        ping_interval=30,
        ping_timeout=10,
    ):
        await asyncio.Future()


# ── Polling mode (Android / low-power devices) ───────────────────────────────

_OLD_POLL_URL = re.compile(r"^(?P<server>https?://[^/]+)/orders/agent/(?P<key>[0-9a-fA-F-]{36})/?$")


def poll_target(argv):
    """(server URL, agent key) from the command line, or None.

        --server https://rasova.net --key <outlet print key>
        --poll https://rasova.net/orders/agent/<key>/      (the old form, still read)

    The key is sent in the X-Agent-Key header, never in a URL: the server no
    longer accepts it in the path, which wrote it into every access log. An
    agent set up with the old --poll URL keeps working: its key is taken out
    of the URL here.
    """
    def value(flag):
        if flag in argv:
            idx = argv.index(flag)
            if idx + 1 < len(argv):
                return argv[idx + 1]
        return None

    server, key = value("--server"), value("--key")
    if server and key:
        return server.rstrip("/"), key
    old = value("--poll")
    if old:
        match = _OLD_POLL_URL.match(old.strip())
        if match:
            return match.group("server"), match.group("key")
    return None


class QueuePoller:
    """
    Collects this restaurant's prints from Rasova's print queue: no open
    port, no firewall rule, outbound HTTPS only.

      1. GET  <server>/orders/agent/jobs/        the jobs waiting for this outlet
      2. send each to its printer
      3. POST <server>/orders/agent/done/<id>/   or failed/<id>/ with the reason
      4. wait `interval` seconds and go again
    Every request carries the outlet's key in the X-Agent-Key header.

    A key the server refuses (403: it was replaced on Setup, Printers) is not
    the end: the agent used to exit, and the sign-in watchdog restarted it
    every 3 seconds, forever, with the same key. Now it says so once, waits
    a minute, and reads the saved key again: running the new setup on this
    PC writes the new key, and printing starts again without a restart.
    """

    REFUSED_WAIT = 60.0

    def __init__(self, server_url, agent_key, *, interval=2.0, printer=None,
                 sleep=time.sleep, saved_key=None):
        self.server = server_url.rstrip("/")
        self.key = agent_key
        self.interval = interval
        self.printer = printer or print_raw_network
        self.sleep = sleep
        # Where a new key can come from while running: the config file.
        self.saved_key = saved_key or (lambda: (queue_target(_load_config()) or (None, None))[1])
        self.refused = False
        self.errors = 0

    def _url(self, tail):
        return f"{self.server}/orders/agent/{tail}"

    def _request(self, url, body=None):
        import urllib.request as _req
        headers = {"User-Agent": f"RasovaAgent/{VERSION}", "X-Agent-Key": self.key}
        if body is None:
            request = _req.Request(url, headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            request = _req.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
        answer = _req.urlopen(request, timeout=15)
        return json.loads(answer.read().decode() or "{}")

    def once(self):
        """One round: collect, print, report. Returns how many printed."""
        import base64
        import urllib.error as _err
        try:
            jobs = self._request(self._url("jobs/")).get("jobs", [])
            if self.refused:
                logger.info("The print key is accepted again: collecting prints.")
            self.refused = False
            self.errors = 0
            printed = 0
            for job in jobs:
                job_id = job["id"]
                net_host = job.get("network_host", "")
                net_port = int(job.get("network_port", 9100))
                data_b64 = job.get("data_b64", "")
                if not data_b64 or not net_host:
                    self._request(self._url(f"failed/{job_id}/"), {"error": "empty job payload"})
                    continue
                data = base64.b64decode(data_b64)
                success, message = self.printer(net_host, net_port, data)
                if success:
                    logger.info("Job #%d printed -> %s:%d (%d bytes)", job_id, net_host, net_port, len(data))
                    self._request(self._url(f"done/{job_id}/"), {})
                    printed += 1
                else:
                    logger.warning("Job #%d failed: %s", job_id, message)
                    self._request(self._url(f"failed/{job_id}/"), {"error": message})
            return printed
        except _err.HTTPError as e:
            if e.code == 403:
                if not self.refused:
                    logger.error("Rasova does not accept this PC's print key (replaced on Setup, Printers?): "
                                 "run the new setup from Setup, Printers, The counter PC on this PC.")
                self.refused = True
            else:
                logger.warning("HTTP %d from server: will retry", e.code)
                self.errors += 1
        except Exception as e:  # noqa: BLE001 -- the network, a printer driver: try again next round
            self.errors += 1
            if self.errors == 1:
                logger.warning("Poll error: %s", e)
            elif self.errors % 30 == 0:
                logger.warning("Still failing after %d attempts: %s", self.errors, e)
        return 0

    def wait(self):
        """Between rounds: the interval, or a minute after a refused key,
        then the saved key again (a new setup may have written one)."""
        if not self.refused:
            self.sleep(self.interval)
            return
        self.sleep(self.REFUSED_WAIT)
        new = self.saved_key()
        if new and new != self.key:
            logger.info("A new print key was saved: using it.")
            self.key = new

    def run_forever(self):
        logger.info("=" * 56)
        logger.info("  Rasova Print Agent v%s: collecting the print queue", VERSION)
        logger.info("  From: %s", self._url("jobs/"))
        logger.info("  Every %.1f s | Platform: %s | Log: %s", self.interval, sys.platform, LOG_PATH)
        logger.info("=" * 56)
        while True:
            self.once()
            self.wait()


def run_poll_mode(server_url: str, agent_key: str, interval: float = 2.0):
    """
    The print queue only, in the foreground: no WebSocket server, no open
    port (a phone in Termux, or a PC started by hand).

    Usage:
        python rasova_agent.py --server https://your-site.com --key <key>
    """
    QueuePoller(server_url, agent_key, interval=interval).run_forever()


def plan(argv, config, websockets_ok):
    """What a start runs: {"queue": (server, key) or None, "bridge": bool}.

    With --server and --key (and no --install): the queue only, in the
    foreground, as before. With no arguments (the sign-in start): the
    restaurant's queue from the saved config, and the local bridge when
    the websockets package is there. Either alone is enough to run."""
    target = poll_target(argv)
    if target is not None:
        return {"queue": usable_target(*target) or target, "bridge": False}
    return {"queue": queue_target(config), "bridge": bool(websockets_ok)}


def run_both(target, *, start_bridge, poller_cls=QueuePoller, thread_cls=None):
    """The sign-in start's two jobs in one process: the queue in a thread
    that never stops on its own, the bridge in the main thread. A bridge
    that cannot open its port (another program holds it) is logged and the
    queue goes on: printing the bills matters more than Find printers."""
    import threading
    thread_cls = thread_cls or threading.Thread
    poller = poller_cls(*target)
    worker = thread_cls(target=poller.run_forever, name="rasova-queue", daemon=True)
    worker.start()
    try:
        start_bridge()
    except OSError as e:
        logger.error("The local bridge could not open port %d (%s): collecting the print queue only.", PORT, e)
        worker.join()
    return poller


def install_autostart_termux_poll(server_url: str, agent_key: str):
    """
    Install a Termux:Boot watchdog that auto-starts polling mode on boot.
    The watchdog loop means Android killing the process just restarts it in 3 s.
    """
    boot_dir = os.path.expanduser("~/.termux/boot")
    os.makedirs(boot_dir, exist_ok=True)

    agent_path = os.path.abspath(__file__)
    boot_script = os.path.join(boot_dir, "rasova_agent.sh")
    log_path    = os.path.join(CONFIG_DIR, "agent.log")

    script = (
        "#!/data/data/com.termux/files/usr/bin/sh\n"
        "# Rasova Agent: auto-generated boot script\n"
        "# termux-wake-lock prevents Android from pausing the CPU\n"
        "termux-wake-lock\n"
        f"SERVER_URL='{server_url}'\n"
        f"AGENT_KEY='{agent_key}'\n"
        "while true; do\n"
        f"    python {agent_path} --server \"$SERVER_URL\" --key \"$AGENT_KEY\" >> {log_path} 2>&1\n"
        "    sleep 3\n"
        "done &\n"
    )

    with open(boot_script, "w", encoding="utf-8") as f:
        f.write(script)
    os.chmod(boot_script, 0o755)

    print()
    print("  ✓ Rasova Agent will start automatically on boot")
    print(f"  Boot script: {boot_script}")
    print(f"  Logs:        {log_path}")
    print()
    print("  IMPORTANT: one-time Android setup (do this once):")
    print("  1. Install Termux:Boot from F-Droid, then open it once")
    print("  2. Android Settings → Apps → Termux → Battery → Unrestricted")
    print()
    print("  To start printing NOW (no reboot needed):")
    print(f"  python {agent_path} --server '{server_url}' --key '{agent_key}'")


def _websockets_ok() -> bool:
    try:
        import websockets  # noqa: F401 (only checks it is installed)
        return True
    except ImportError:
        return False


def run(argv) -> int:
    """The command line. Returns the exit code."""
    global _agent_config
    if "--install" in argv:
        target = poll_target(argv)
        if ("--server" in argv or "--key" in argv or "--poll" in argv) and (target is None or usable_target(*target) is None):
            print("Usage: python rasova_agent.py --server https://<restaurant>.rasova.net --key <print key> --install")
            print("  Setup, Printers, The counter PC gives the exact line.")
            return 1
        install_autostart(target=usable_target(*target) if target else None, start_now=target is not None)
        return 0

    if "--install-termux" in argv:
        install_autostart_termux()
        return 0

    if "--uninstall" in argv:
        uninstall_autostart()
        return 0

    _agent_config = _load_config()
    todo = plan(argv, _agent_config, _websockets_ok())

    # The queue only, in the foreground: a phone in Termux, or by hand.
    if poll_target(argv) is not None:
        server_url, agent_key = todo["queue"]
        if "--install-boot" in argv:
            install_autostart_termux_poll(server_url, agent_key)
        else:
            run_poll_mode(server_url, agent_key)
        return 0
    if "--poll" in argv or "--server" in argv:
        print("Usage: python rasova_agent.py --server https://your-site.com --key <outlet print key>")
        return 1

    if todo["queue"] is None and not todo["bridge"]:
        logger.error("websockets not installed -- run: pip install websockets")
        return 1

    logger.info("Loaded config from %s (%d outlet(s))", _config_path(), len(_agent_config.get("printers", {})))
    try:
        if todo["queue"] and todo["bridge"]:
            run_both(todo["queue"], start_bridge=lambda: asyncio.run(main()))
        elif todo["queue"]:
            logger.info("websockets not installed: collecting the print queue only (no local bridge).")
            QueuePoller(*todo["queue"]).run_forever()
        else:
            asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Rasova Print Agent stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv))
