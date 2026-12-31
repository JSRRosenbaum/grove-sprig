#!/usr/bin/env python3
"""How much CPU the app uses, and how often it draws, in fixed scenarios.

    scripts/bench.py [--bin target/release/herdr-app] [--seconds 20] [--sample]

Runs the app on its own temporary home and core session, so nothing of yours
is touched; prints the artifact folder and keeps it after cleanup. Requires hc
on PATH and the Python running this script. Both scenario sets use only Python
fixture programs. The window must stay
visible while it runs (hidden windows aren't drawn, which flatters the
numbers). Per scenario: CPU % of the app, the core and its holder
(averaged over the run, 100 = one core), and draws per second (window
renders, terminal renders, terminal grid paints). --sample also takes a
macOS `sample` profile per scenario into the bench folder.

--events opts aggregate scenarios into native event and per-view summaries.
--interactions replaces aggregate scenarios with opt-in interaction
measurements. Follow its prompts with real input in the isolated window.
Script-view samples are elapsed wall time, not CPU time. CPU paint is not
GPU presentation, and a command acknowledgement is not input-to-screen.
Script-view outcomes distinguish measured render success, error and unknown.
Host API samples are per-render sums of synchronous wall time, not per-call
latency; nested calls can overlap and asynchronous completion is not measured.
Scroll and selection report affected-terminal CPU paint only; coalesced newer
states are separate. Paste and forwarded-scroll data may not be a reply.
Native window_active is GPUI cached activity, not OS foreground or continuous
focus. Windows foreground/background values are OS spot observations.
Input cohorts separate terminal and input kind; next data is observational.
Keyboard and paste focus changes end tracking; forwarded scroll has no focus gate.
The local pipe and complete-frame reader boundaries do not prove remote delivery
or echo. Older next-data events lack reader receipt qualification. Paired
UI-ingest-to-CPU-paint samples use same-interaction timestamps, not percentile
subtraction. Missing stages have no latency value.
Older input CPU-paint samples may use cached VT frames. A retained capability
marks builds that require a successful fresh VT update before input CPU paint.
No private configuration is retained in artifacts; templates are staged transiently.
Clipboard contents are not copied by the harness.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
import shutil
import subprocess
import sys
import time
import tempfile

ROOT = None
APP_HOME = None
SESSION = None
EVENTS = False
HERE = os.path.dirname(os.path.abspath(__file__))

# Like an agent: a spinner line redrawn in place, text streaming below it.
AGENT = r"""
import sys, time, itertools
sys.stdout.write("\033]7501;state=working:app=pi\033\\")
words = "the quick brown fox reads the diff and writes a careful patch for the failing test".split()
spin = itertools.cycle("|/-\\")
n = 0
while True:
    n += 1
    line = " ".join(words[(n + i) % len(words)] for i in range(12))
    sys.stdout.write(f"\r\033[K{line} {n}\n\033[2m{next(spin)} working {n // 20}s\033[0m")
    sys.stdout.flush()
    time.sleep(0.05)
"""

# Like an agent's screen while it works: a screenful once, then its status line
# redrawn in place 10 times a second, and a new line now and then.
TUI = r"""
import sys, time, itertools
w = sys.stdout.write
w("\033]7501;state=working:app=pi\033\\")
for i in range(40):
    w(f"\033[3{i % 7 + 1}m{i:3}\033[0m the agent read the diff, ran the tests and wrote a careful patch\r\n")
spin = itertools.cycle("\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f")
n = 0
while True:
    n += 1
    if n % 20 == 0:
        w(f"\r\033[2K{n:5} another line of output\r\n")
    w(f"\r\033[2K\033[36m{next(spin)}\033[0m working {n // 10}s  esc to interrupt")
    sys.stdout.flush()
    time.sleep(0.1)
"""

# Agents that only report: idle, or working without a word of output (the
# spinners are all that moves), or working with a title that animates.
REPORTS = r"""
import sys, time, itertools
state = sys.argv[1]
sys.stdout.write(f"\033]7501;state={'idle' if state == 'idle' else 'working'}:app=pi\033\\")
sys.stdout.flush()
spin = itertools.cycle("\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f")
while True:
    if state == "title":
        sys.stdout.write(f"\033]2;{next(spin)} working\007")
        sys.stdout.flush()
    time.sleep(0.1)
"""


def env():
    e = dict(os.environ)
    e.update(
        HERDR_APP_HOME=APP_HOME or f"{ROOT}/home",
        HC_SESSION=SESSION,  # Short name avoids macOS socket-path limits.
        XDG_STATE_HOME=f"{ROOT}/state",
        PYTHONIOENCODING="utf-8",
        HERDR_APP_NO_SOUND="1",
        HERDR_APP_BENCH=f"{ROOT}/frames.jsonl",
        WAYLAND_DISPLAY=e.get("WAYLAND_DISPLAY", ""),
    )
    if EVENTS:
        e["HERDR_APP_BENCH_EVENTS"] = "1"
    else:
        e.pop("HERDR_APP_BENCH_EVENTS", None)
    for key in ("HC_SOCKET", "HC_TERMINAL_ID", "HC_TERMINAL_SOCKET", "HC_SCOPE"):
        e.pop(key, None)
    e["XDG_CONFIG_HOME"] = f"{ROOT}/config"
    return e


def do(bin, command, args=None, window=None):
    cmd = [bin] + (["--window", str(window)] if window is not None else [])
    cmd += ["do", command] + ([json.dumps(args)] if args else [])
    # A fresh window takes a moment to read its layout and refuses until then.
    for _ in range(50):
        out = subprocess.run(cmd, env=env(), capture_output=True, text=True, encoding="utf-8")
        if out.returncode == 0 or "unavailable" not in out.stdout + out.stderr:
            break
        time.sleep(0.2)
    if out.returncode != 0:
        sys.exit(f"bench: {command} failed: {out.stdout}{out.stderr}")
    return json.loads(out.stdout or "{}")


def windows_process(pid):
    """Process CPU seconds and working set, using the same one-core CPU scale as ps."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4

    class Memory(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "peak", "working", "pool_peak", "pool", "nonpaged_peak", "nonpaged", "pagefile", "pagefile_peak")]

    memory = Memory()
    memory.cb = ctypes.sizeof(memory)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Memory), wintypes.DWORD]
    handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)
    if not handle:
        return None, None
    try:
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        cpu = None
        if kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(system), ctypes.byref(user)):
            ticks = lambda t: (t.dwHighDateTime << 32) + t.dwLowDateTime
            cpu = (ticks(system) + ticks(user)) / 1e7
        rss = memory.working / 1024**2 if psapi.GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb) else None
        return cpu, rss
    finally:
        kernel.CloseHandle(handle)

def classify_windows_desktop(session, console, connection, lock, station, thread, input_desktop):
    """Classify a point-in-time observation without retaining desktop names."""
    if session == 0:
        return {"status": "unqualified", "reason": "Session 0 is not an interactive desktop"}
    if session is None or console is None or connection is None or lock not in (0, 1):
        return {"status": "unverified", "reason": "Windows session state unavailable"}
    if session != console or connection != 0:
        return {"status": "unqualified", "reason": "session is not the active interactive console"}
    if lock == 0:
        return {"status": "unqualified", "reason": "Windows reports the session is locked"}
    if not station or not thread or not input_desktop:
        return {"status": "unverified", "reason": "desktop state unavailable or access denied"}
    if (station.casefold() != "winsta0" or thread.casefold() != "default" or
            input_desktop.casefold() != thread.casefold()):
        return {"status": "unqualified", "reason": "input and thread desktops are not the same standard user desktop"}
    return {"status": "qualified"}


def desktop_state():
    """Read-only spot check; never switch desktops or retain desktop/user names."""
    if sys.platform != "win32":
        return {"status": "not_applicable"}
    unknown = {"status": "unverified", "reason": "Windows desktop state unavailable"}
    # Microsoft documents reversed WTS lock flags on Windows 7/Server 2008 R2.
    if sys.getwindowsversion()[:2] <= (6, 1):
        return unknown
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        user = ctypes.WinDLL("user32", use_last_error=True)
        wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
        kernel.GetCurrentProcessId.restype = wintypes.DWORD
        kernel.GetCurrentThreadId.restype = wintypes.DWORD
        kernel.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        kernel.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
        session = wintypes.DWORD()
        if not kernel.ProcessIdToSessionId(kernel.GetCurrentProcessId(), ctypes.byref(session)):
            return unknown
        console = kernel.WTSGetActiveConsoleSessionId()
        console = None if console == 0xFFFFFFFF else console

        # WTSINFOEX's union is aligned by its LARGE_INTEGER members. Only read
        # the Level 1 prefix; user and station strings in the buffer are ignored.
        class Level1Prefix(ctypes.Structure):
            _fields_ = [("session", wintypes.DWORD), ("connection", ctypes.c_int), ("lock", wintypes.LONG)]
        class LevelData(ctypes.Union):
            _fields_ = [("level1", Level1Prefix), ("alignment", ctypes.c_int64)]
        class SessionInfo(ctypes.Structure):
            _fields_ = [("level", wintypes.DWORD), ("data", LevelData)]
        wts.WTSQuerySessionInformationW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
        wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
        wts.WTSFreeMemory.restype = None
        buffer, size = ctypes.c_void_p(), wintypes.DWORD()
        connection = lock = None
        if wts.WTSQuerySessionInformationW(None, session.value, 25, ctypes.byref(buffer), ctypes.byref(size)):
            try:
                if buffer.value and size.value >= ctypes.sizeof(SessionInfo):
                    info = ctypes.cast(buffer, ctypes.POINTER(SessionInfo)).contents
                    if info.level == 1 and info.data.level1.session == session.value:
                        connection, lock = info.data.level1.connection, info.data.level1.lock
            finally:
                wts.WTSFreeMemory(buffer)

        user.GetProcessWindowStation.restype = wintypes.HANDLE
        user.GetThreadDesktop.argtypes = [wintypes.DWORD]
        user.GetThreadDesktop.restype = wintypes.HANDLE
        user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user.OpenInputDesktop.restype = wintypes.HANDLE
        user.CloseDesktop.argtypes = [wintypes.HANDLE]
        user.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        def object_name(handle):
            name, needed = ctypes.create_unicode_buffer(256), wintypes.DWORD()
            if handle and user.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
                return name.value
            return None
        station = object_name(user.GetProcessWindowStation())
        thread = object_name(user.GetThreadDesktop(kernel.GetCurrentThreadId()))
        input_handle = user.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
        try:
            input_desktop = object_name(input_handle)
        finally:
            if input_handle:
                user.CloseDesktop(input_handle)
        return classify_windows_desktop(session.value, console, connection, lock, station, thread, input_desktop)
    except (OSError, AttributeError, ValueError):
        return unknown


def desktop_qualified(state):
    return state.get("status") in ("qualified", "not_applicable")



def window_state(pid):
    """Windows observations only: visible does not imply unoccluded or presented."""
    if sys.platform != "win32":
        return {"visibility": "unavailable", "activity": "unavailable", "display_hz": None, "occlusion": "unavailable", "bounds": None}
    user = ctypes.WinDLL("user32")
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    for name in ("IsWindowVisible", "IsIconic"):
        getattr(user, name).argtypes = [wintypes.HWND]
    windows = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and not user.GetWindow(hwnd, 4):  # unowned top-level window
            windows.append(hwnd)
        return True
    user.EnumWindows(callback_type(visit), 0)
    if not windows:
        return {"visibility": "no-window", "activity": "unavailable", "display_hz": None, "occlusion": "unavailable", "bounds": None}
    hwnd = next((w for w in windows if user.IsWindowVisible(w)), windows[0])
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetWindowRect.restype = wintypes.BOOL
    rect = wintypes.RECT()
    bounds = None
    if user.GetWindowRect(hwnd, ctypes.byref(rect)):
        bounds = {"x": rect.left, "y": rect.top, "width": rect.right - rect.left,
                  "height": rect.bottom - rect.top,
                  "coordinate_source": "Win32 GetWindowRect screen coordinates; subject to DPI virtualization and window borders"}
    class Monitor(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                    ("flags", wintypes.DWORD), ("device", wintypes.WCHAR * 32)]
    user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user.MonitorFromWindow.restype = wintypes.HANDLE
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Monitor)]
    monitor = Monitor()
    monitor.cb = ctypes.sizeof(monitor)
    gdi = ctypes.WinDLL("gdi32")
    gdi.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID]
    gdi.CreateDCW.restype = wintypes.HDC
    gdi.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi.DeleteDC.argtypes = [wintypes.HDC]
    dc = gdi.CreateDCW("DISPLAY", monitor.device, None, None) if user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 2), ctypes.byref(monitor)) else None
    hz = gdi.GetDeviceCaps(dc, 116) if dc else 0
    if dc:
        gdi.DeleteDC(dc)
    return {"visibility": "minimized" if user.IsIconic(hwnd) else "visible" if user.IsWindowVisible(hwnd) else "hidden",
            "activity": "foreground" if user.GetForegroundWindow() == hwnd else "background",
            "display_hz": hz if hz > 1 else None, "occlusion": "unavailable", "bounds": bounds}


def cpu_seconds(pid):
    """Total CPU time of a process so far ([[dd-]hh:]mm:ss[.ff])."""
    if sys.platform == "win32":
        return windows_process(pid)[0]
    out = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    if not out:
        return None
    days, _, rest = out.rpartition("-")
    parts = [float(p) for p in rest.split(":")]
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return secs + (int(days) * 86400 if days else 0)


def rusage(pid):
    """macOS: instructions, cycles, energy (nJ) and idle wakeups so far.

    CPU % depends on which core ran us (Apple Silicon moves work between
    fast and slow cores); instructions and energy don't."""
    if sys.platform != "darwin":
        return None
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    buf = (ctypes.c_uint64 * 64)()  # rusage_info_v6: 16-byte uuid, then u64 fields
    if lib.proc_pid_rusage(int(pid), 6, ctypes.byref(buf)) != 0:
        return None
    f = lambda i: buf[2 + i]  # skip the uuid
    # CPU times are in mach time units (not ns on Apple Silicon).
    tb = (ctypes.c_uint32 * 2)()
    ctypes.CDLL("/usr/lib/libSystem.dylib").mach_timebase_info(ctypes.byref(tb))
    ns = lambda t: t * tb[0] // tb[1]
    return {"instructions": f(29), "cycles": f(30), "energy_nj": f(40), "wakeups": f(2) + f(3), "user_ns": ns(f(0)), "system_ns": ns(f(1))}


def rss_mb(pid):
    if sys.platform == "win32":
        rss = windows_process(pid)[1]
        return round(rss) if rss is not None else None
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return round(int(out) / 1024) if out else None


def core_pids():
    out = subprocess.run(["hc", "server", "status", "--json"], env=env(), capture_output=True, text=True, encoding="utf-8").stdout
    s = json.loads(out or "{}")
    holders = [h["pid"] for h in s.get("holders", [])]
    return s.get("pid"), holders


def end_terminals(local_only=False):
    """End terminals in the isolated local core; report failures for cleanup."""
    out = subprocess.run(["hc", "ls", "--json"], env=env(), capture_output=True, text=True, encoding="utf-8")
    if out.returncode:
        return {"listed": False, "kill_failures": None}
    try:
        terminals = json.loads(out.stdout or "{}").get("terminals", [])
    except ValueError:
        return {"listed": False, "kill_failures": None}
    addresses = [t["address"] for t in terminals
                 if "address" in t and (not local_only or "/" not in t["address"])]
    failures = 0
    for address in addresses:
        result = subprocess.run(["hc", "kill", address], env=env(), capture_output=True)
        failures += result.returncode != 0
    return {"listed": True, "terminals": len(addresses), "kill_failures": failures}


def cleanup_remote(target, session, remote_python):
    """Stop only terminals/core in our generated remote session, over SSH."""
    import re
    import shlex
    import queue
    import threading
    result = {"session": session, "target": "operator-supplied (not recorded)",
              "terminal_enumeration": "not attempted", "core_stop": "not attempted",
              "core_stopped_confirmed": None, "confirmation_status": "not attempted",
              "confirmation_scope": "pre-stop reported core PID only; no core client after stop"}
    if not re.fullmatch(r"hb[0-9a-f]{24}", session):
        result["core_stop"] = "refused: session is not the generated benchmark format"
        return result
    def ssh(command):
        try:
            return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", target,
                                   f"HC_SESSION={session} hc {command}"],
                                  env=env(), capture_output=True, text=True, encoding="utf-8", timeout=15, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            return None
    def state(out):
        if out is None or out.returncode:
            return None
        try:
            value = json.loads(out.stdout)
            return value if isinstance(value, dict) else None
        except ValueError:
            return None
    before = state(ssh("server status --json"))
    if before is None:
        result["core_stop"] = "unverified: remote session status unavailable"
        return result
    needs_pid = before.get("running") is False or ("pid" in before and before["pid"] is None)
    pid = None if needs_pid else before.get("pid")
    if not needs_pid and (type(pid) is not int or pid <= 0):
        result["core_stop"] = "unverified: remote status has no valid core pid"
        return result
    if needs_pid:
        # A prior server may be stopped while fixture holders are still parked.
        # Enumerating this isolated session can start it; it must then be stopped.
        result["pre_stop_status"] = "no core reported; enumerating the isolated session may start it"
    listing = state(ssh("ls --json"))
    if listing is not None and isinstance(listing.get("terminals"), list):
        terminals = listing["terminals"]
        failures = 0
        for terminal in terminals:
            address = terminal.get("address", "")
            if not isinstance(address, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", address):
                failures += 1
                continue
            ended = ssh(f"kill -- {address}")
            failures += ended is None or ended.returncode != 0
        result["terminal_enumeration"] = "complete"
        result["terminals"] = len(terminals)
        result["terminal_kill_failures"] = failures
    else:
        result["terminal_enumeration"] = "failed"
    if needs_pid:
        refreshed = state(ssh("server status --json"))
        pid = refreshed.get("pid") if refreshed else None
        if type(pid) is not int or pid <= 0:
            stopped = ssh("server stop --json")
            result["core_stop"] = "accepted" if stopped is not None and stopped.returncode == 0 else "failed"
            result["confirmation_status"] = "unavailable: no pre-stop PID"
            return result
    result["core_pid_before_stop"] = pid
    # Pin the status-reported PID *before* stop. A core CLI status request
    # after stop can revive the session, so the watcher never invokes hc.
    probe = r"""
import json, os, select, sys
if sys.platform != "linux" or not hasattr(os, "pidfd_open"):
    print(json.dumps({"ready": "unsupported"}), flush=True)
else:
    try:
        fd = os.pidfd_open(int(sys.argv[1]), 0)
    except ProcessLookupError:
        print(json.dumps({"ready": "pid_absent_before_stop"}), flush=True)
    except OSError:
        print(json.dumps({"ready": "unavailable"}), flush=True)
    else:
        try:
            print(json.dumps({"ready": "watching"}), flush=True)
            if sys.stdin.readline():
                poller = select.poll()
                poller.register(fd, select.POLLIN)
                ready = poller.poll(10000)
                exited = any(flags & (select.POLLIN | select.POLLHUP) for _, flags in ready)
                print(json.dumps({"status": "exited" if exited else "not_confirmed"}), flush=True)
        finally:
            os.close(fd)
"""
    watcher = None
    ready_status = "unavailable"
    try:
        watcher = subprocess.Popen(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", target,
             f"{shlex.quote(remote_python)} -u -c {shlex.quote(probe)} {pid}"],
            env=env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1)
        lines = queue.Queue(maxsize=1)
        stream = watcher.stdout
        def read_ready():
            try:
                lines.put(stream.readline())
            except (OSError, ValueError, AttributeError):
                lines.put("")
        threading.Thread(target=read_ready, daemon=True).start()
        message = json.loads(lines.get(timeout=8))
        ready_status = message.get("ready", "unavailable")
        if ready_status not in ("watching", "unsupported", "pid_absent_before_stop", "unavailable"):
            ready_status = "unavailable"
    except (OSError, RuntimeError, ValueError, AttributeError, queue.Empty):
        if watcher is not None:
            try:
                watcher.kill()
            except OSError:
                pass
            try:
                watcher.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            watcher = None
    result["confirmation_status"] = ready_status
    try:
        stopped = ssh("server stop --json")
        result["core_stop"] = "accepted" if stopped is not None and stopped.returncode == 0 else "failed"
        if watcher is not None:
            try:
                if ready_status == "watching":
                    output, _ = watcher.communicate(input="\n", timeout=15)
                    observed = json.loads(output)
                    status = observed.get("status") if watcher.returncode == 0 else None
                    result["confirmation_status"] = status if status in ("exited", "not_confirmed") else "unavailable"
                    if status == "exited":
                        result["core_stopped_confirmed"] = True
                else:
                    watcher.communicate(timeout=2)
            except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
                result["confirmation_status"] = "unavailable"
    finally:
        if watcher is not None and watcher.poll() is None:
            try:
                watcher.kill()
            except OSError:
                pass
            try:
                watcher.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
    return result


def frames_since(offset):
    with open(f"{ROOT}/frames.jsonl", "rb") as f:
        lines = f.readlines()[offset:]
    rows = [r for line in lines if line.strip() and (not EVENTS or line.endswith(b"\n"))
            for r in [json.loads(line)] if "type" not in r]
    n = max(len(rows), 1)
    totals = {k: sum(r.get(k, 0) for r in rows) for k in ("window", "terminal", "grid", "rows", "window_ms", "frame_ms", "scripts", "script_ms", "materialize", "materialize_ms")}
    result = {k: round(v / n, 1) for k, v in totals.items()}
    result["render_to_paint_ms"] = round(totals["frame_ms"] / totals["window"], 3) if totals["window"] else None
    return result


def frame_lines():
    try:
        with open(f"{ROOT}/frames.jsonl", "rb") as f:
            return sum(1 for _ in f)
    except FileNotFoundError:
        return 0


ONLY = None  # --only: measure this scenario alone (the others are still set up)


def measure(name, app, seconds, sample):
    if ONLY and name != ONLY:
        return {"scenario": name, "skipped": True}
    core, holders = core_pids()
    procs = {"app": [app], "core": [core] if core else [], "holder": holders}
    time.sleep(3)  # let the scenario settle
    every = [p for ps in procs.values() for p in ps]
    before = {k: [cpu_seconds(p) or 0 for p in ps] for k, ps in procs.items()}
    ru_before = [rusage(p) for p in every]
    row = {"scenario": name, "window_start": window_state(app)}
    desktop_start = desktop_state()
    if not desktop_qualified(desktop_start):
        return {**unsupported(name, desktop_start["reason"]), "desktop_start": desktop_start,
                "window_start": row["window_start"]}
    row["desktop_start"] = desktop_start
    start, offset = time.monotonic(), frame_lines()
    if EVENTS:
        event_offset = complete_offset(event_path(0))
        row["harness_monotonic_start_ns"] = time.monotonic_ns()
        row["wall_start_unix_ns"] = time.time_ns()
    time.sleep(seconds)
    if EVENTS:
        row["harness_monotonic_end_ns"] = time.monotonic_ns()
        row["wall_end_unix_ns"] = time.time_ns()
    took = time.monotonic() - start
    desktop_end = desktop_state()
    row["desktop_end"] = desktop_end
    if not desktop_qualified(desktop_end):
        row.update(status="unsupported", reason=desktop_end["reason"])
    after = {k: [cpu_seconds(p) or 0 for p in ps] for k, ps in procs.items()}
    ru_after = [rusage(p) for p in every]
    row["window_end"] = window_state(app)
    for k in procs:
        row[k + "_cpu"] = round(100 * (sum(after[k]) - sum(before[k])) / took, 1)
    if all(ru_before) and all(ru_after):
        d = lambda key: sum(a[key] - b[key] for a, b in zip(ru_after, ru_before)) / took
        row["minstr"] = round(d("instructions") / 1e6, 1)  # million instructions/s, all three
        row["mw"] = round(d("energy_nj") / 1e6, 1)  # mJ/s = mW
        row["wakeups"] = round(d("wakeups"), 1)
        # The app alone: time in its own code, and in the kernel on its behalf
        # (the GPU driver, the window server), which a `sample` profile doesn't show.
        app_ru = (ru_before[0], ru_after[0])
        row["app_user_ms"] = round((app_ru[1]["user_ns"] - app_ru[0]["user_ns"]) / took / 1e6, 1)
        row["app_system_ms"] = round((app_ru[1]["system_ns"] - app_ru[0]["system_ns"]) / took / 1e6, 1)
    if EVENTS:
        # Freeze the asynchronous drain before potentially slow frame processing.
        time.sleep(.25)
        event_end_offset = complete_offset(event_path(0))
    row.update(frames_since(offset))
    row["app_mb"] = rss_mb(app)
    if EVENTS:
        row["event_file"] = os.path.basename(event_path(0))
        row["event_offset"] = event_offset
        row["event_end_offset"] = event_end_offset
        row["event_scope"] = EVENT_SCOPE
        row["native"] = summarize_events(read_events(event_path(0), event_offset, event_end_offset))
    if sys.platform == "darwin":  # CPU per thread (ps -M), to see which thread costs
        out = subprocess.run(["ps", "-M", "-p", str(app)], capture_output=True, text=True).stdout
        with open(f"{ROOT}/threads-{name}.txt", "w") as f:
            f.write(out)
    if sample and shutil.which("sample"):
        subprocess.run(["sample", str(app), "8", "-file", f"{ROOT}/sample-{name}.txt"], capture_output=True)
    if "minstr" in row:
        print(f"{name:16} {row['minstr']:7.1f} Minstr/s {row['mw']:6.1f} mW {row['wakeups']:6.1f} wakeups/s  (app+core+holder)  "
              f"app: user {row['app_user_ms']} ms/s, kernel {row['app_system_ms']} ms/s", flush=True)
    print(f"{name:16} window {row['window_end']} render-to-paint elapsed {row['render_to_paint_ms']} ms/draw", flush=True)
    print(f"{name:16} app {row['app_cpu']:5.1f}%  core {row['core_cpu']:5.1f}%  holder {row['holder_cpu']:5.1f}%  "
          f"draws/s window {row['window']:5.1f} terminal {row['terminal']:5.1f} grid {row['grid']:5.1f} rows {row['rows']:6.1f}  "
          f"render {row['window_ms']:5.1f} frame {row['frame_ms']:5.1f} ms/s  "
          f"mods: js {row['scripts']:4.1f}/s {row['script_ms']:5.1f} ms/s, native {row['materialize']:4.1f}/s {row['materialize_ms']:5.1f} ms/s  "
          f"{row['app_mb']} MB",
          flush=True)
    return row


# A deterministic echo program, not a shell and not a synthetic key driver.
# It never records input. Remote Unix uses the same program via python3 -c.
ECHO = r"""
import os, sys
if os.name == "nt":
    import msvcrt
    sys.stdout.write("SPRIG_ECHO_READY\r\n"); sys.stdout.flush()
    while True:
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            msvcrt.getwch()
        else:
            sys.stdout.write(ch); sys.stdout.flush()
else:
    import tty
    tty.setraw(sys.stdin.fileno())
    os.write(1, b"SPRIG_ECHO_READY\r\n")
    while True:
        data = os.read(0, 4096)
        if not data: break
        os.write(1, data)
"""

TRANSCRIPT = r"""
import sys, time
for i in range(12000):
    sys.stdout.write(f"line {i:05d}  the quick brown fox reads a deterministic transcript 0123456789\r\n")
sys.stdout.write("SPRIG_TRANSCRIPT_READY\r\n"); sys.stdout.flush()
while True: time.sleep(60)
"""

KITTY = r"""
import base64, sys, time
image = base64.b64encode(bytes([48, 128, 224, 255]) * 64).decode()
for i in range(128):
    sys.stdout.write(f"\033_Ga=T,f=32,s=8,v=8,q=2;{image}\033\\ image {i:03}\r\n")
sys.stdout.write("SPRIG_KITTY_READY\r\n"); sys.stdout.flush()
while True: time.sleep(60)
"""


def distribution(values, threshold_us=50000):
    """Linear-interpolated percentiles, with n and an explicit stall threshold."""
    ordered = sorted(values)
    def pct(fraction):
        if not ordered:
            return None
        position = (len(ordered) - 1) * fraction
        lo = int(position)
        hi = min(lo + 1, len(ordered) - 1)
        return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo), 2)
    return {"n": len(ordered), "unit": "us", "p50": pct(.50), "p95": pct(.95),
            "p99": pct(.99), "max": ordered[-1] if ordered else None,
            "long_stall_threshold_us": threshold_us,
            "long_stall_count": sum(v >= threshold_us for v in ordered)}


def complete_offset(path):
    """Byte offset after the last complete JSONL line, even during a write."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            while pos:
                size = min(pos, 4096)
                pos -= size
                f.seek(pos)
                data = f.read(size)
                index = data.rfind(b"\n")
                if index >= 0:
                    return pos + index + 1
    except FileNotFoundError:
        pass
    return 0


FRESH_INPUT_PAINT_CAPABILITY = "terminal_input_cpu_paint_requires_fresh_vt"
EVENT_SCOPE = ("complete lines in [event_offset, event_end_offset), plus preceding view labels, terminal labels, "
               "host function labels and capabilities; end captured after post-interval sampling and a "
               "250ms asynchronous drain")


def read_events(path, offset, end_offset=None):
    """Read phase events up to a frozen byte boundary, retaining earlier static metadata."""
    if end_offset is None:
        end_offset = complete_offset(path)
    rows = []
    def add(line, prefix=False):
        try:
            row = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(row, dict):
            return
        label = row.get("type") == "metadata" and row.get("stage") in ("script_view_label", "terminal_label", "host_function_label")
        capability = row.get("type") == "capability"
        if label or capability or (not prefix and row.get("type") in ("event", "metric", "clock", "fingerprint")):
            rows.append(row)
    try:
        with open(path, "rb") as f:
            # Labels and capabilities may predate the phase. Earlier timing
            # samples must never enter its statistics.
            remaining = min(offset, end_offset)
            while remaining > 0:
                line = f.readline(remaining)
                if not line:
                    break
                remaining -= len(line)
                if line.endswith(b"\n") and any(name in line for name in
                                               (b'"script_view_label"', b'"terminal_label"', b'"host_function_label"',
                                                b'"capability"')):
                    add(line, prefix=True)
            f.seek(offset)
            data = f.read(max(0, end_offset - offset))
    except FileNotFoundError:
        return []
    # A concurrent writer's unfinished final line belongs to the next read.
    data = data[:data.rfind(b"\n") + 1]
    for line in data.splitlines():
        add(line)
    return rows


INPUT_BOUNDARY_MEANINGS = {
    "terminal_input_writer_queue_wait": "Local enqueue-attempt start to writer beginning the pipe write; not remote delivery.",
    "terminal_input_pipe_write": "Wall time in the local child pipe write_all, including failures.",
    "terminal_input_pipe_write_complete": "Trace origin to local pipe write completion; not a core or remote acknowledgement.",
    "terminal_input_pipe_write_failed": "Trace origin to local pipe write failure; not a remote acknowledgement.",
    "terminal_data_received_after_input": ("Trace origin to complete frame read by the local background reader. "
                                           "Receipt is after enqueue-attempt start; the frame may be unrelated output."),
    "terminal_reader_to_ui": ("Local complete-frame receipt to UI ingestion, including routing and UI scheduling; "
                              "the frame may be unrelated output."),
    "terminal_gesture_cpu_paint_after_data": ("Scroll handler dispatch to affected terminal CPU grid paint after next "
                                              "same-terminal data; not proof of a response or GPU presentation."),
    "terminal_ui_ingest_to_cpu_paint": ("Same input's UI-ingested data to CPU paint, paired by interaction timestamps; "
                                        "fresh VT-frame provenance requires a capability, and GPU presentation is not measured."),
}


def summarize_input_cohorts(events, fresh_input_paint_windows=()):
    """Separate input stages by terminal, key category, origin and observed outcome."""
    import math
    kinds = {"text", "edit", "submit", "navigation", "control", "ime_commit", "paste", "scroll", "unknown"}
    terminal_stages = {
        "terminal_key_dispatch", "terminal_key_dispatch_unlinked",
        "terminal_key_action_dispatch", "terminal_action_dispatch_unlinked",
        "terminal_text_commit_dispatch", "terminal_paste_dispatch", "terminal_scroll_dispatch",
        "terminal_input_enqueue_attempted", "terminal_input_not_enqueued",
        "terminal_first_data_ingested_after_input", "terminal_cpu_paint_after_data",
        "terminal_tracking_ended_focus_change", "terminal_tracking_ended_view_dropped",
        "terminal_input_cancelled_on_disconnect", "terminal_input_sample_evicted",
        "terminal_paint_sample_evicted",
    }
    terminal_stages.update(INPUT_BOUNDARY_MEANINGS)
    ended_stages = {
        "terminal_tracking_ended_focus_change": "tracking_ended_focus_change",
        "terminal_tracking_ended_view_dropped": "tracking_ended_view_dropped",
        "terminal_input_cancelled_on_disconnect": "cancelled_on_disconnect",
        "terminal_input_sample_evicted": "input_sample_evicted",
        "terminal_paint_sample_evicted": "paint_sample_evicted",
    }
    address_labels, conflicting_addresses = {}, set()
    trace_views, trace_kinds, trace_origins, terminal_traces = {}, {}, {}, set()
    for event in events:
        window, view = event.get("window_id"), event.get("terminal_view_id")
        if event.get("type") == "metadata" and event.get("stage") == "terminal_label":
            data = event.get("data")
            address = data.get("label") if isinstance(data, dict) else None
            if type(window) is int and type(view) is int and isinstance(address, str) and address:
                key = (window, view)
                if key in address_labels and address_labels[key] != address:
                    conflicting_addresses.add(key)
                else:
                    address_labels[key] = address
            continue
        stage, interaction = event.get("stage"), event.get("interaction_id")
        if event.get("type") != "event" or (stage not in terminal_stages and stage != "gpui_keystroke_intercept"):
            continue
        if type(interaction) is not int or interaction < 0:
            continue
        window = window if type(window) is int else None
        key = (window, interaction)
        if stage in terminal_stages:
            terminal_traces.add(key)
            if type(view) is int and view >= 0:
                trace_views.setdefault(key, set()).add(view)
        kind = event.get("input_kind")
        if isinstance(kind, str):
            trace_kinds.setdefault(key, set()).add(kind if kind in kinds else "unknown")
        if stage in ("gpui_keystroke_intercept", "terminal_text_commit_dispatch",
                     "terminal_key_dispatch_unlinked", "terminal_action_dispatch_unlinked",
                     "terminal_paste_dispatch", "terminal_scroll_dispatch"):
            trace_origins.setdefault(key, set()).add(stage)

    cohorts, unassigned_intercepts = {}, 0
    for event in events:
        stage = event.get("stage")
        if event.get("type") != "event" or (stage not in terminal_stages and stage != "gpui_keystroke_intercept"):
            continue
        window = event.get("window_id")
        window = window if type(window) is int else None
        interaction = event.get("interaction_id")
        interaction = interaction if type(interaction) is int and interaction >= 0 else None
        trace_key = (window, interaction) if interaction is not None else None
        if stage == "gpui_keystroke_intercept" and trace_key not in terminal_traces:
            unassigned_intercepts += 1
            continue
        direct_view = event.get("terminal_view_id")
        candidates = trace_views.get(trace_key, set())
        view = direct_view if type(direct_view) is int and direct_view >= 0 else (
            next(iter(candidates)) if len(candidates) == 1 else None)
        candidates = trace_kinds.get(trace_key, set())
        raw_kind = event.get("input_kind")
        if len(candidates) > 1:
            kind = "unknown"
        elif isinstance(raw_kind, str):
            kind = raw_kind if raw_kind in kinds else "unknown"
        else:
            kind = next(iter(candidates)) if len(candidates) == 1 else "unknown"
        cohorts.setdefault((window, view, kind), []).append(event)

    results = []
    coverage_stages = {
        "enqueue_attempted": "terminal_input_enqueue_attempted",
        "not_enqueued": "terminal_input_not_enqueued",
        "next_data": "terminal_first_data_ingested_after_input",
        "cpu_paint_after_data": "terminal_cpu_paint_after_data",
        "forwarded_scroll_cpu_paint_after_data": "terminal_gesture_cpu_paint_after_data",
        "focus_change_tracking_ended": "terminal_tracking_ended_focus_change",
        "view_dropped_tracking_ended": "terminal_tracking_ended_view_dropped",
        "cancelled_on_disconnect": "terminal_input_cancelled_on_disconnect",
        "input_sample_evicted": "terminal_input_sample_evicted",
        "paint_sample_evicted": "terminal_paint_sample_evicted",
    }
    for (window, view, kind), samples in cohorts.items():
        address_key = (window, view)
        address = (address_labels.get(address_key)
                   if window is not None and view is not None and address_key not in conflicting_addresses else None)
        attribution = ("unattributed_window" if window is None else "view_unavailable" if view is None
                       else "conflicting_labels" if address_key in conflicting_addresses
                       else "resolved" if address is not None else "address_unavailable")
        stage_ids, coverage = {}, {}
        for alias, stage in coverage_stages.items():
            selected = [sample for sample in samples if sample.get("stage") == stage]
            ids = {sample["interaction_id"] for sample in selected
                   if type(sample.get("interaction_id")) is int and sample["interaction_id"] >= 0}
            stage_ids[stage] = ids
            coverage[alias] = {"events": len(selected), "linked_interactions": len(ids),
                               "without_interaction_id": sum(type(sample.get("interaction_id")) is not int
                                                             or sample["interaction_id"] < 0 for sample in selected)}
        attempts = stage_ids["terminal_input_enqueue_attempted"]
        paints = stage_ids["terminal_cpu_paint_after_data"]
        scroll_paints = stage_ids["terminal_gesture_cpu_paint_after_data"]
        not_enqueued = stage_ids["terminal_input_not_enqueued"]
        ended_by_id = {}
        for stage, outcome in ended_stages.items():
            for interaction in stage_ids[stage]:
                ended_by_id.setdefault(interaction, set()).add(outcome)
        ended = set(ended_by_id)
        unresolved = attempts - paints - scroll_paints - ended
        completed_focus = (attempts & paints) - ended - not_enqueued
        coverage["attempts_with_next_data_observed"] = len(attempts & stage_ids["terminal_first_data_ingested_after_input"])
        coverage["attempts_with_cpu_paint_without_tracking_end"] = len((attempts & paints) - ended)
        coverage["attempts_with_forwarded_scroll_cpu_paint_without_tracking_end"] = len((attempts & scroll_paints) - ended)
        coverage["attempts_with_next_data_without_tracking_end"] = len(
            (attempts & stage_ids["terminal_first_data_ingested_after_input"]) - ended)
        coverage["completed_focus_interactions"] = len(completed_focus)
        coverage["conflicting_enqueue_observations"] = len(attempts & not_enqueued)
        coverage["focus_change_ended_without_enqueue_observed"] = len(
            stage_ids["terminal_tracking_ended_focus_change"] - attempts)
        coverage["unresolved_attempt_interactions"] = len(unresolved)
        coverage["unresolved_attempt_interaction_ids"] = sorted(unresolved)
        coverage["note"] = ("Counts overlap; an observed tracking end censors that interaction even if data was already seen. "
                            "Where focus tracking applies, callbacks can coalesce; forwarded scroll has no focus gate. "
                            "Phase boundaries or dropped samples can hide completions or later tracking ends.")

        stage_groups, invalid_durations = {}, 0
        for event in samples:
            stage, duration = event.get("stage"), event.get("duration_us")
            if type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0:
                invalid_durations += 1
                continue
            interaction = event.get("interaction_id")
            interaction = interaction if type(interaction) is int and interaction >= 0 else None
            trace_key = (window, interaction) if interaction is not None else None
            origins = trace_origins.get(trace_key, set())
            local_origins = {
                "terminal_first_data_ingested_after_input": "input_enqueue_attempted",
                "terminal_input_writer_queue_wait": "input_enqueue_attempt_start",
                "terminal_input_pipe_write": "local_pipe_write_begin",
                "terminal_reader_to_ui": "background_reader_complete_frame",
                "terminal_ui_ingest_to_cpu_paint": "ui_data_ingestion",
            }
            if stage in local_origins:
                origin = local_origins[stage]
            else:
                origin = next((candidate for candidate in ("gpui_keystroke_intercept", "terminal_text_commit_dispatch",
                                                            "terminal_key_dispatch_unlinked", "terminal_action_dispatch_unlinked",
                                                            "terminal_paste_dispatch", "terminal_scroll_dispatch")
                               if candidate in origins), "unattributed")
            endings = ended_by_id.get(interaction, set()) if interaction is not None else set()
            if interaction is None:
                outcome = "without_interaction_id"
            elif len(endings) > 1:
                outcome = "multiple_tracking_terminations"
            elif endings:
                outcome = next(iter(endings))
            elif interaction in not_enqueued and interaction in attempts:
                outcome = "conflicting_enqueue_observations"
            elif interaction in not_enqueued:
                outcome = "input_not_enqueued"
            elif interaction in paints:
                outcome = "cpu_paint_observed"
            elif interaction in scroll_paints:
                outcome = "forwarded_scroll_cpu_paint_observed"
            elif interaction in attempts:
                outcome = "unresolved"
            else:
                outcome = "no_enqueue_attempt_observed"
            stage_groups.setdefault((stage, origin, outcome), []).append(event)
        meanings = {
            "terminal_input_not_enqueued": "No core input was enqueued; this is not a tracking cancellation.",
            "terminal_first_data_ingested_after_input": "Attempted enqueue to next same-terminal data ingestion; observational, not guaranteed echo.",
            "terminal_cpu_paint_after_data": ("Trace origin to CPU paint after observed data; fresh VT-frame provenance "
                                              "requires a capability, and this is not GPU presentation."),
            "terminal_tracking_ended_focus_change": "Trace origin to focus-change tracking termination; this does not mean the pane is hidden.",
            "terminal_tracking_ended_view_dropped": "Trace origin to view destruction ending measurement tracking.",
        }
        meanings.update(INPUT_BOUNDARY_MEANINGS)
        def sample_summary(selected):
            durations = [event["duration_us"] for event in selected]
            timestamps = [event["timestamp_us"] for event in selected if type(event.get("timestamp_us")) in (int, float)]
            stalls = [event for event in selected if event["duration_us"] >= 50000]
            return {**distribution(durations),
                    "native_timestamp_first_us": min(timestamps) if timestamps else None,
                    "native_timestamp_last_us": max(timestamps) if timestamps else None,
                    "long_stalls": [{key: event.get(key) for key in ("interaction_id", "timestamp_us", "duration_us")}
                                    for event in stalls]}
        stages = []
        for (stage, origin, outcome), selected in stage_groups.items():
            stages.append({"stage": stage, "origin": origin, "outcome": outcome,
                           "meaning": meanings.get(stage, "Elapsed from the reported trace origin to this stage."),
                           **sample_summary(selected)})
        all_data = [event for (stage, _origin, _outcome), selected in stage_groups.items()
                    if stage == "terminal_first_data_ingested_after_input" for event in selected]
        completed_data = [event for event in all_data if event.get("interaction_id") in completed_focus]
        receipts, enqueue_times = {}, {}
        for event in samples:
            interaction, timestamp = event.get("interaction_id"), event.get("timestamp_us")
            if type(interaction) is not int or type(timestamp) not in (int, float) or not math.isfinite(timestamp):
                continue
            if event.get("stage") == "terminal_data_received_after_input":
                receipts.setdefault(interaction, []).append(timestamp)
            elif event.get("stage") == "terminal_input_enqueue_attempted":
                enqueue_times.setdefault(interaction, []).append(timestamp)
        def receipt_qualified(event):
            interaction, timestamp = event.get("interaction_id"), event.get("timestamp_us")
            if type(interaction) is not int or type(timestamp) not in (int, float) or not math.isfinite(timestamp):
                return False
            candidates, starts = receipts.get(interaction, []), enqueue_times.get(interaction, [])
            return (len(candidates) == 1 and len(starts) <= 1 and candidates[0] <= timestamp
                    and (not starts or starts[0] <= candidates[0]))
        qualified_data = [event for event in all_data if receipt_qualified(event)]
        unqualified_data = [event for event in all_data if not receipt_qualified(event)]
        boundary_stages = {}
        for stage in INPUT_BOUNDARY_MEANINGS:
            selected = [event for (name, _origin, _outcome), group in stage_groups.items()
                        if name == stage for event in group]
            by_origin = {}
            for (name, origin, _outcome), group in stage_groups.items():
                if name == stage:
                    by_origin.setdefault(origin, []).extend(group)
            boundary_stages[stage] = {
                "all_observed": sample_summary(selected),
                "completed_focus": sample_summary([event for event in selected
                                                    if event.get("interaction_id") in completed_focus]),
                "by_origin": {origin: {
                    "all_observed": sample_summary(group),
                    "completed_focus": sample_summary([event for event in group
                                                        if event.get("interaction_id") in completed_focus]),
                } for origin, group in by_origin.items()},
                "origin_note": ("All-observed and completed-focus aggregates can mix trace origins; "
                                "use by_origin for GPUI-ingress latency."),
            }
        completed_paint = []
        for (stage, origin, outcome), selected in stage_groups.items():
            if stage == "terminal_cpu_paint_after_data" and outcome == "cpu_paint_observed":
                selected = [event for event in selected if event.get("interaction_id") in completed_focus]
                if selected:
                    completed_paint.append({"origin": origin, **sample_summary(selected)})
        results.append({"window_id": window, "terminal_view_id": view, "terminal_address": address,
                        "address_attribution": attribution, "input_kind": kind,
                        "all_observed_next_data": sample_summary(all_data),
                        "next_data_receipt_qualified": sample_summary(qualified_data),
                        "next_data_receipt_qualification_unavailable": sample_summary(unqualified_data),
                        "next_data_qualification_note": ("Qualification requires an observed same-input local reader event; "
                                                         "older v2 data and lost reader samples are UI-ingest next-data only. "
                                                         "No observation proves echo or remote acknowledgement."),
                        "boundary_stages": boundary_stages,
                        "completed_focus_cohort": {
                            "interactions": len(completed_focus),
                            "paint_freshness": ("not_applicable" if kind == "scroll" else
                                                "fresh_vt_update_required" if window in fresh_input_paint_windows else "unverified"),
                            "condition": ("Enqueue attempt and CPU paint observed without an observed tracking termination or conflicting enqueue. "
                                          "GPUI focus callbacks can coalesce A-to-B-to-A, so continuous focus is not proven. "
                                          "Next data is not guaranteed echo; CPU paint is not presentation."),
                            "next_data": sample_summary(completed_data),
                            "next_data_receipt_qualified": sample_summary([event for event in qualified_data
                                                                            if event.get("interaction_id") in completed_focus]),
                            "next_data_receipt_qualification_unavailable": sample_summary([event for event in unqualified_data
                                                                                           if event.get("interaction_id") in completed_focus]),
                            "cpu_paint_by_origin": completed_paint},
                        "stages": stages, "coverage": coverage, "invalid_duration_events": invalid_durations})
    results.sort(key=lambda item: (item["window_id"] is None, item["window_id"] or 0,
                                   item["terminal_view_id"] is None, item["terminal_view_id"] or 0,
                                   item["input_kind"]))
    return results, unassigned_intercepts


def summarize_gesture_cohorts(events):
    """Keep affected-terminal gesture paints and censoring separate from presentation."""
    import math
    kinds = {"scroll", "selection_start", "selection_drag", "selection_end"}
    dispatches = {"terminal_scroll_dispatch", "terminal_selection_dispatch"}
    outcomes = {"terminal_gesture_cpu_paint", "terminal_gesture_cpu_paint_after_data",
                "terminal_gesture_noop", "terminal_gesture_state_unknown", "terminal_gesture_sample_evicted",
                "terminal_gesture_tracking_ended_view_dropped", "terminal_gesture_cancelled_on_disconnect",
                "terminal_gesture_cancelled_on_selection_cancel",
                "terminal_input_not_enqueued", "terminal_input_sample_evicted", "terminal_paint_sample_evicted",
                "terminal_input_cancelled_on_disconnect", "terminal_tracking_ended_view_dropped"}
    stages = dispatches | outcomes | {"terminal_gesture_state_updated", "terminal_input_enqueue_attempted"}
    labels, conflicts, cohorts = {}, set(), {}
    for event in events:
        window, view = event.get("window_id"), event.get("terminal_view_id")
        if event.get("type") == "metadata" and event.get("stage") == "terminal_label":
            data = event.get("data")
            label = data.get("label") if isinstance(data, dict) else None
            if type(window) is int and type(view) is int and view >= 0 and isinstance(label, str) and label:
                key = (window, view)
                if key in labels and labels[key] != label:
                    conflicts.add(key)
                else:
                    labels[key] = label
            continue
        if event.get("type") != "event" or event.get("stage") not in stages:
            continue
        kind = event.get("input_kind")
        if not isinstance(kind, str) or kind not in kinds:
            # These stages also carry ordinary keyboard/paste input; only the
            # gesture-specific ones are retained when their kind is unavailable.
            if not event.get("stage", "").startswith("terminal_gesture_") and event.get("stage") not in dispatches:
                continue
            kind = "unknown"
        window = window if type(window) is int else None
        view = view if type(view) is int and view >= 0 else None
        cohorts.setdefault((window, view, kind), []).append(event)

    def sample_summary(samples):
        valid = [sample for sample in samples if type(sample.get("duration_us")) in (int, float)
                 and math.isfinite(sample["duration_us"]) and sample["duration_us"] >= 0]
        timestamps = [sample["timestamp_us"] for sample in valid if type(sample.get("timestamp_us")) in (int, float)
                      and math.isfinite(sample["timestamp_us"])]
        stalls = [sample for sample in valid if sample["duration_us"] >= 50000]
        return {**distribution([sample["duration_us"] for sample in valid]),
                "invalid_duration_events": len(samples) - len(valid),
                "native_timestamp_first_us": min(timestamps) if timestamps else None,
                "native_timestamp_last_us": max(timestamps) if timestamps else None,
                "long_stalls": [{key: sample.get(key) for key in
                                 ("interaction_id", "timestamp_us", "duration_us", "state_version", "painted_state_version")}
                                for sample in stalls[:50]],
                "long_stalls_truncated": max(0, len(stalls) - 50)}

    results = []
    for (window, view, kind), samples in cohorts.items():
        address_key = (window, view)
        address = labels.get(address_key) if window is not None and view is not None and address_key not in conflicts else None
        attribution = ("unattributed_window" if window is None else "view_unavailable" if view is None
                       else "conflicting_labels" if address_key in conflicts else
                       "resolved" if address is not None else "address_unavailable")
        by_stage, traces = {}, {}
        for event in samples:
            stage, interaction = event["stage"], event.get("interaction_id")
            by_stage.setdefault(stage, []).append(event)
            if window is not None and view is not None and type(interaction) is int and interaction >= 0:
                traces.setdefault(interaction, {}).setdefault(stage, []).append(event)
        meanings = {
            "terminal_gesture_state_updated": "Gesture handler dispatch to synchronous VT state-update completion.",
            "terminal_gesture_cpu_paint": "Gesture handler dispatch to end of affected terminal CPU grid paint.",
            "terminal_gesture_cpu_paint_after_data": INPUT_BOUNDARY_MEANINGS["terminal_gesture_cpu_paint_after_data"],
        }
        stage_rows = [{"stage": stage, "meaning": meanings.get(stage), **sample_summary(selected)}
                      for stage, selected in by_stage.items()]
        dispatch_ids = {interaction for interaction, trace in traces.items() if dispatches.intersection(trace)}
        outcome_ids = {interaction for interaction, trace in traces.items() if outcomes.intersection(trace)}
        conflicting = {interaction for interaction, trace in traces.items() if len(outcomes.intersection(trace)) > 1}
        coverage = {
            stage: {"events": len(selected),
                    "linked_interactions": len({event["interaction_id"] for event in selected
                                                if window is not None and view is not None
                                                and type(event.get("interaction_id")) is int and event["interaction_id"] >= 0})}
            for stage, selected in by_stage.items()}
        coverage.update({"dispatch_interactions": len(dispatch_ids), "terminal_outcome_interactions": len(outcome_ids),
                         "dispatch_without_terminal_outcome": len(dispatch_ids - outcome_ids),
                         "terminal_outcome_without_dispatch": len(outcome_ids - dispatch_ids),
                         "conflicting_terminal_outcomes": len(conflicting),
                         "note": ("Phase boundaries and dropped event samples can hide either endpoint or an outcome; "
                                  "missing paint is not zero latency. Focus changes do not end gesture tracking.")})
        exact, coalesced = [], []
        invalid_pairs = sum(1 for event in by_stage.get("terminal_gesture_cpu_paint", [])
                            if window is None or view is None or type(event.get("interaction_id")) is not int
                            or event["interaction_id"] < 0)
        for interaction, trace in traces.items():
            updates = trace.get("terminal_gesture_state_updated", [])
            paints = trace.get("terminal_gesture_cpu_paint", [])
            if not paints:
                continue
            if interaction in conflicting or len(updates) != 1 or len(paints) != 1:
                invalid_pairs += len(paints)
                continue
            update, paint = updates[0], paints[0]
            update_data, paint_data = update.get("data"), paint.get("data")
            update_data = update_data if isinstance(update_data, dict) else {}
            paint_data = paint_data if isinstance(paint_data, dict) else {}
            version, paint_version = update_data.get("state_version"), paint_data.get("state_version")
            captured, merged = paint_data.get("painted_state_version"), paint_data.get("coalesced")
            start, end = update.get("timestamp_us"), paint.get("timestamp_us")
            if (type(version) is not int or version < 0 or type(paint_version) is not int or paint_version != version
                    or type(captured) is not int or captured < version or type(merged) is not bool
                    or merged != (captured > version) or type(start) not in (int, float)
                    or type(end) not in (int, float) or not math.isfinite(start) or not math.isfinite(end) or end < start):
                invalid_pairs += 1
                continue
            paired = {"interaction_id": interaction, "timestamp_us": end, "duration_us": end - start,
                      "state_version": version, "painted_state_version": captured}
            (coalesced if merged else exact).append(paired)
        results.append({
            "window_id": window, "terminal_view_id": view, "terminal_address": address,
            "address_attribution": attribution, "input_kind": kind, "coverage": coverage, "stages": stage_rows,
            "state_update_to_terminal_cpu_paint": {
                "matching_tracked_state_version": sample_summary(exact),
                "newer_tracked_state_coalesced": sample_summary(coalesced),
                "unpaired_or_invalid_cpu_paint_events": invalid_pairs,
                "boundary": ("Synchronous VT state-update completion to end of the affected terminal CPU grid paint, "
                             "paired by window, terminal, interaction and tracked state version. Versions track observed "
                             "local gesture changes only; untracked VT changes may overwrite the original state even when "
                             "versions match. A newer coalesced state does not prove the original state was painted. "
                             "OS gesture ingress and GPU presentation are not measured.")},
            "dispatch_to_terminal_cpu_paint": ("Use terminal_gesture_cpu_paint in stages: scroll handler entry or selection "
                                                "dispatch after focus/link routing to affected terminal CPU grid paint. "
                                                "Forwarded scroll's paint-after-data is observational, not proof that the data was a reply.")})
    results.sort(key=lambda item: (item["window_id"] is None, item["window_id"] or 0,
                                   item["terminal_view_id"] is None, item["terminal_view_id"] or 0,
                                   item["input_kind"]))
    return results




def paired_ui_paints(events):
    """Pair only unique same-window, same-interaction endpoint timestamps."""
    import math
    pairs = {}
    for event in events:
        stage = event.get("stage")
        window, interaction = event.get("window_id"), event.get("interaction_id")
        timestamp = event.get("timestamp_us")
        if (event.get("type") != "event" or stage not in
                ("terminal_first_data_ingested_after_input", "terminal_cpu_paint_after_data")
                or type(window) is not int or type(interaction) is not int or interaction < 0
                or type(timestamp) not in (int, float) or not math.isfinite(timestamp)):
            continue
        pairs.setdefault((window, interaction), {}).setdefault(stage, []).append(event)
    paired = []
    for endpoints in pairs.values():
        data = endpoints.get("terminal_first_data_ingested_after_input", [])
        paint = endpoints.get("terminal_cpu_paint_after_data", [])
        if len(data) != 1 or len(paint) != 1:
            continue
        start, end = data[0], paint[0]
        if end["timestamp_us"] < start["timestamp_us"]:
            continue
        if (type(start.get("terminal_view_id")) is int and type(end.get("terminal_view_id")) is int
                and start["terminal_view_id"] != end["terminal_view_id"]):
            continue
        paired.append({**end, "stage": "terminal_ui_ingest_to_cpu_paint",
                       "duration_us": end["timestamp_us"] - start["timestamp_us"]})
    return paired


def summarize_events(events):
    import math
    events = list(events) + paired_ui_paints(events)
    groups, totals, dropped = {}, {}, 0
    labels, conflicting_labels, views = {}, set(), {}
    host_labels, conflicting_host_labels, host_functions = {}, set(), {}
    unkeyed_views, unkeyed_host_samples = 0, 0
    host_stages = ("host_function_arguments", "host_function_native", "host_function_result")
    for event in events:
        if event.get("type") != "metadata":
            continue
        stage, window = event.get("stage"), event.get("window_id")
        data = event.get("data")
        label = data.get("label") if isinstance(data, dict) else None
        if stage == "script_view_label":
            identity, known, conflicts = event.get("view_id"), labels, conflicting_labels
        elif stage == "host_function_label":
            identity = data.get("host_function_id") if isinstance(data, dict) else None
            known, conflicts = host_labels, conflicting_host_labels
        else:
            continue
        if (type(window) is not int or type(identity) is not int or identity < 0
                or not isinstance(label, str) or not label):
            continue
        key = (window, identity)
        if key in known and known[key] != label:
            conflicts.add(key)
        else:
            known[key] = label
    origins = {}
    origin_stages = {"command_dispatch_start": "command dispatch",
                     "terminal_key_dispatch_unlinked": "unlinked terminal key callback",
                     "terminal_text_commit_dispatch": "text commit callback",
                     "gpui_keystroke_intercept": "GPUI key ingress",
                     "terminal_paste_dispatch": "terminal paste dispatch",
                     "terminal_scroll_dispatch": "terminal scroll dispatch",
                     "terminal_selection_dispatch": "terminal selection dispatch"}
    # Later, more specific origins override command dispatch for linked shortcuts.
    for stage, origin in origin_stages.items():
        for event in events:
            if event.get("stage") == stage and event.get("interaction_id") is not None:
                origins[(event.get("window_id"), event["interaction_id"])] = origin
    for event in events:
        stage = event.get("stage")
        if stage == "event_samples_dropped":
            dropped += event.get("count", 0)
        elif event.get("type") in ("capability", "clock", "fingerprint", "metadata"):
            continue
        elif stage in ("js_render_interval_total", "materialize_interval_total"):
            entry = totals.setdefault(stage, {"count": 0, "duration_us": 0})
            entry["count"] += event.get("count", 0)
            entry["duration_us"] += event.get("duration_us", 0)
        elif isinstance(event.get("duration_us"), (int, float)) and stage:
            # Preserve null attribution rather than crediting another window.
            local_origins = {"terminal_input_writer_queue_wait": "local enqueue-attempt start",
                             "terminal_first_data_ingested_after_input": "input enqueue attempt",
                             "terminal_input_pipe_write": "local pipe write begin",
                             "terminal_reader_to_ui": "background reader complete frame",
                             "terminal_vt_apply": "VT write call begin",
                             "terminal_ui_ingest_to_cpu_paint": "UI data ingestion"}
            origin = local_origins.get(stage, origins.get((event.get("window_id"), event.get("interaction_id")), "unattributed"))
            key = (stage, event.get("window_id"), origin)
            groups.setdefault(key, []).append(event)
        if event.get("type") == "event" and stage == "script_view_render":
            view, window, duration = event.get("view_id"), event.get("window_id"), event.get("duration_us")
            if type(view) is not int or view < 0 or type(duration) not in (int, float) or duration < 0:
                unkeyed_views += 1
            else:
                # A null/invalid window remains unattributed; never borrow a
                # label from another window merely because its view ID matches.
                window = window if type(window) is int else None
                views.setdefault((window, view), []).append(event)
        elif event.get("type") == "event" and stage in host_stages:
            window, view, duration = event.get("window_id"), event.get("view_id"), event.get("duration_us")
            data = event.get("data")
            host_id = data.get("host_function_id") if isinstance(data, dict) else None
            if (type(view) is not int or view < 0 or type(host_id) is not int or host_id < 0
                    or type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0):
                unkeyed_host_samples += 1
            else:
                window = window if type(window) is int else None
                host_functions.setdefault((window, view, host_id), {}).setdefault(stage, []).append(event)
    result = []
    for (stage, window, origin), samples in groups.items():
        durations = [s["duration_us"] for s in samples]
        timestamps = [s["timestamp_us"] for s in samples if isinstance(s.get("timestamp_us"), (int, float))]
        stalls = [s for s in samples if s["duration_us"] >= 50000]
        result.append({"stage": stage, "window_id": window, "origin": origin, **distribution(durations),
                       "meaning": ("Wall time in Vt::write per ingested DATA frame; not input-attributed, UI scheduling, or paint."
                                   if stage == "terminal_vt_apply" else INPUT_BOUNDARY_MEANINGS.get(stage)),
                       "native_timestamp_first_us": min(timestamps) if timestamps else None,
                       "native_timestamp_last_us": max(timestamps) if timestamps else None,
                       "long_stalls": [{k: s.get(k) for k in ("interaction_id", "timestamp_us", "duration_us")}
                                       for s in stalls[:50]],
                       "long_stalls_truncated": max(0, len(stalls) - 50)})
    def activity_groups(samples, with_calls=False):
        result = {}
        for activity, value in (("gpui_active", True), ("gpui_inactive", False), ("unknown", None)):
            selected = [sample for sample in samples
                        if (sample.get("window_active") if type(sample.get("window_active")) is bool else None) is value]
            entry = {"total_duration_us": sum(sample["duration_us"] for sample in selected) if selected else None,
                     **distribution([sample["duration_us"] for sample in selected])}
            if with_calls:
                counts = [sample["count"] for sample in selected
                          if type(sample.get("count")) is int and sample["count"] >= 0]
                entry["calls_observed"] = sum(counts) if counts else None
                entry["samples_without_call_count"] = len(selected) - len(counts)
            result[activity] = entry
        return result
    script_views = []
    for (window, view), samples in views.items():
        key = (window, view)
        label = labels.get(key) if window is not None and key not in conflicting_labels else None
        attribution = ("unattributed_window" if window is None else "conflicting_labels" if key in conflicting_labels
                       else "resolved" if label is not None else "label_unavailable")
        durations = [s["duration_us"] for s in samples]
        timestamps = [s["timestamp_us"] for s in samples if isinstance(s.get("timestamp_us"), (int, float))]
        stalls = [s for s in samples if s["duration_us"] >= 50000]
        by_activity = activity_groups(samples)
        def measured_outcome(sample):
            data = sample.get("data")
            success = data.get("success") if isinstance(data, dict) else None
            return ("success" if success else "error") if type(success) is bool else "unknown"
        by_outcome = {}
        for outcome in ("success", "error", "unknown"):
            selected = [sample for sample in samples if measured_outcome(sample) == outcome]
            outcome_timestamps = [sample["timestamp_us"] for sample in selected
                                  if type(sample.get("timestamp_us")) in (int, float)]
            outcome_stalls = [sample for sample in selected if sample["duration_us"] >= 50000]
            by_outcome[outcome] = {
                "total_duration_us": sum(sample["duration_us"] for sample in selected) if selected else None,
                **distribution([sample["duration_us"] for sample in selected]),
                "native_timestamp_first_us": min(outcome_timestamps) if outcome_timestamps else None,
                "native_timestamp_last_us": max(outcome_timestamps) if outcome_timestamps else None,
                "long_stalls": [{key: sample.get(key) for key in ("interaction_id", "timestamp_us", "duration_us")}
                                for sample in outcome_stalls[:50]],
                "long_stalls_truncated": max(0, len(outcome_stalls) - 50)}
        script_views.append({"window_id": window, "view_id": view, "label": label, "attribution": attribution,
                             "time_basis": "elapsed wall time, not CPU time; totals may include overlapping work",
                             "by_activity": by_activity,
                             "by_outcome": by_outcome,
                             "outcome_basis": ("The measured engine-render Result; missing or non-boolean success is unknown. "
                                               "Overall and by_activity include all outcomes."),
                             "total_duration_us": sum(durations), **distribution(durations),
                             "native_timestamp_first_us": min(timestamps) if timestamps else None,
                             "native_timestamp_last_us": max(timestamps) if timestamps else None,
                             "long_stalls": [{k: s.get(k) for k in ("interaction_id", "timestamp_us", "duration_us")}
                                             for s in stalls[:50]],
                             "long_stalls_truncated": max(0, len(stalls) - 50)})
    script_views.sort(key=lambda item: item["total_duration_us"], reverse=True)
    host_results = []
    for (window, view, host_id), stages in host_functions.items():
        host_key, view_key = (window, host_id), (window, view)
        label = host_labels.get(host_key) if window is not None and host_key not in conflicting_host_labels else None
        attribution = ("unattributed_window" if window is None else "conflicting_labels" if host_key in conflicting_host_labels
                       else "resolved" if label is not None else "label_unavailable")
        view_label = labels.get(view_key) if window is not None and view_key not in conflicting_labels else None
        view_attribution = ("unattributed_window" if window is None else "conflicting_labels" if view_key in conflicting_labels
                            else "resolved" if view_label is not None else "label_unavailable")
        stage_results = []
        for stage, samples in stages.items():
            durations = [sample["duration_us"] for sample in samples]
            timestamps = [sample["timestamp_us"] for sample in samples
                          if type(sample.get("timestamp_us")) in (int, float) and math.isfinite(sample["timestamp_us"])]
            counts = [sample["count"] for sample in samples
                      if type(sample.get("count")) is int and sample["count"] >= 0]
            stalls = [sample for sample in samples if sample["duration_us"] >= 50000]
            stage_results.append({
                "stage": stage, "total_duration_us": sum(durations), **distribution(durations),
                "calls_observed": sum(counts) if counts else None,
                "samples_without_call_count": len(samples) - len(counts),
                "by_activity": activity_groups(samples, with_calls=True),
                "native_timestamp_first_us": min(timestamps) if timestamps else None,
                "native_timestamp_last_us": max(timestamps) if timestamps else None,
                "long_stalls": [{key: sample.get(key) for key in ("timestamp_us", "duration_us", "count")}
                                for sample in stalls[:50]],
                "long_stalls_truncated": max(0, len(stalls) - 50)})
        host_results.append({
            "window_id": window, "view_id": view, "view_label": view_label, "view_attribution": view_attribution,
            "host_function_id": host_id, "label": label, "attribution": attribution, "stages": stage_results,
            "time_basis": ("Each sample is the per-render sum of synchronous elapsed wall time, not per-call latency. "
                           "Call counts are stage attempts; errors can prevent later stages. "
                           "Reentrant or nested calls may overlap, so stage or API totals must not be added. "
                           "Later asynchronous completion is not measured.")})
    host_results.sort(key=lambda item: (item["window_id"] is None, item["window_id"] or 0,
                                        item["view_id"], item["host_function_id"]))
    def ids(stage):
        return {(e.get("window_id"), e["interaction_id"]) for e in events
                if e.get("stage") == stage and e.get("interaction_id") is not None}
    attempts = ids("terminal_input_enqueue_attempted")
    first_data = ids("terminal_first_data_ingested_after_input")
    paint = ids("terminal_cpu_paint_after_data") | ids("terminal_gesture_cpu_paint_after_data")
    freshness_markers = [event for event in events
                         if event.get("type") == "capability" and event.get("stage") == FRESH_INPUT_PAINT_CAPABILITY]
    fresh_input_paint_windows = {event["window_id"] for event in freshness_markers
                                 if type(event.get("window_id")) is int and event["window_id"] > 0}
    input_cohorts, unassigned_intercepts = summarize_input_cohorts(events, fresh_input_paint_windows)
    input_windows = fresh_input_paint_windows | {cohort["window_id"] for cohort in input_cohorts}
    return {"stages": result, "interval_totals": totals, "dropped_events": dropped,
            "script_views": script_views, "script_views_unkeyed_samples": unkeyed_views,
            "host_functions": host_results, "host_functions_unkeyed_samples": unkeyed_host_samples,
            "input_cohorts": input_cohorts,
            "input_paint_freshness": {
                "default": "unverified",
                "by_window": [{"window_id": window,
                               "status": "fresh_vt_update_required" if window in fresh_input_paint_windows else "unverified"}
                              for window in sorted(input_windows, key=lambda value: (value is None, value or 0))],
                "unattributed_capability_events": sum(type(event.get("window_id")) is not int or event["window_id"] <= 0
                                                      for event in freshness_markers),
                "scope": ("For each matching window, the keyboard/paste terminal_cpu_paint_after_data event and paired "
                          "UI-ingest-to-paint timing. Capability signals a successful fresh VT render-state update is "
                          "required before CPU paint; it does not prove echo or GPU presentation. Absence may reflect "
                          "an older build or dropped capability, so provenance is unverified. Forwarded scroll has a separate paint stage.")},
            "gesture_cohorts": summarize_gesture_cohorts(events),
            "input_cohort_unassigned_intercepts": {
                "events": unassigned_intercepts,
                "note": "Unassociated GPUI intercepts are not necessarily terminal input."},
            "input_coverage": {"attempted_enqueue_interactions_observed": len(attempts),
                               "attempts_without_first_data_in_scope": len(attempts - first_data),
                               "attempts_without_cpu_paint_in_scope": len(attempts - paint),
                               "note": "event loss and phase boundaries can hide completions; not proof of failed delivery"},
            "clock": "native process-relative monotonic microseconds; not comparable across processes",
            "semantics": {
                "key": "key dispatch/attempted enqueue/paint are elapsed from linked GPUI key ingress, otherwise from the unlinked key or text callback",
                "first_data": ("Elapsed from attempted input enqueue to next UI-ingested same-terminal data. "
                               "Older v2 rows lack local receipt qualification and can include already-queued data; "
                               "input delivery is unproven and data may be unrelated output."),
                "command": "elapsed from linked GPUI key ingress, or from command dispatch start for RPC/unlinked commands",
                "render": "window render/CPU paint, terminal grid paint, and sampled row build are stage-local durations",
                "gpui_activity": ("Buckets use only the sample's direct window_active boolean, GPUI cached Window::is_window_active. "
                                  "This is not OS foreground or continuous focus; missing and non-boolean values are unknown. "
                                  "OS foreground/background comes only from Windows window_state spot observations."),
                "missing": "missing input or paint is not a zero; CPU paint is not GPU presentation",
                "input_cohorts": ("Kinds absent or inconsistent in a trace remain unknown, not plain text. Next data may be unrelated; "
                                  "CPU paint is not presentation. Keyboard and paste focus changes end tracking without implying a pane is hidden; "
                                  "forwarded scroll has no focus gate."),
                "gesture_cohorts": ("Affected-terminal CPU paint, not OS gesture ingress or GPU presentation. "
                                    "Newer coalesced states do not prove the original state was painted."),
                "generic_input_stages": "Generic stages mix input kinds and are not typing percentiles; use the cohort stages and outcomes.",
                "generic_host_stages": ("Generic host stages mix views and APIs; use host_functions for per-render attribution. "
                                        "Nested wall-time samples can overlap; do not sum stages or APIs.")},
            "sampling": "native: at most 4096 samples/tick, bounded queue; view events share the budget and drops are not attributed per view; terminal row builds are sampled 1-in-16",
            "gpu_presentation": "not measured"}


def status(bin, window):
    cmd = [bin, "--window", str(window), "status"]
    out = subprocess.run(cmd, env=env(), capture_output=True, text=True, encoding="utf-8", timeout=10)
    if out.returncode:
        raise RuntimeError("isolated window status unavailable")
    return json.loads(out.stdout)


def fixture_ready(terminal, marker, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        out = subprocess.run(["hc", "read", terminal, "--lines", "20"], env=env(),
                             capture_output=True, text=True, encoding="utf-8", timeout=5)
        if out.returncode == 0 and marker in out.stdout:
            return True
        time.sleep(.2)
    return False


def event_path(index):
    return f"{ROOT}/frames.jsonl" if index == 0 else f"{ROOT}/frames-window-{index + 1}.jsonl"


def begin_observation(pid, index):
    core, holders = core_pids()
    procs = {"app": [pid], "core": [core] if core else [], "holder": holders}
    before = {key: [cpu_seconds(p) for p in pids] for key, pids in procs.items()}
    window_start = window_state(pid)
    offset = complete_offset(event_path(index))
    desktop_start = desktop_state()
    return {"procs": procs, "before": before, "window_start": window_start,
            "offset": offset, "desktop_start": desktop_start, "start_ns": time.monotonic_ns(),
            "wall_start_ns": time.time_ns()}


def end_observation(observation, pid, index):
    end_ns, wall_end_ns = time.monotonic_ns(), time.time_ns()
    desktop_end = desktop_state()
    seconds = (end_ns - observation["start_ns"]) / 1e9
    cpus = {}
    for key, pids in observation["procs"].items():
        after = [cpu_seconds(p) for p in pids]
        before = observation["before"][key]
        cpus[key + "_cpu_percent"] = (
            round(100 * sum(a - b for a, b in zip(after, before)) / seconds, 1)
            if seconds > 0 and all(v is not None for v in before + after) else None)
    # Native writes are asynchronous; this drain can include events just outside
    # the measured interval. Native timestamps and the file offsets are retained.
    time.sleep(.25)
    event_end_offset = complete_offset(event_path(index))
    events = read_events(event_path(index), observation["offset"], event_end_offset)
    return {"harness_monotonic_start_ns": observation["start_ns"], "harness_monotonic_end_ns": end_ns,
            "wall_start_unix_ns": observation["wall_start_ns"], "wall_end_unix_ns": wall_end_ns,
            "event_file": os.path.basename(event_path(index)), "event_offset": observation["offset"],
            "event_end_offset": event_end_offset, "event_scope": EVENT_SCOPE,
            "desktop_start": observation["desktop_start"], "desktop_end": desktop_end,
            "window_start": observation["window_start"], "window_end": window_state(pid),
            "process_cpu": cpus, "app_working_set_mb": rss_mb(pid), "native": summarize_events(events)}


def focused_view(bin, window):
    """Selected view and its focused terminal, or no terminal if unobservable."""
    try:
        current = status(bin, window)
        out = subprocess.run([bin, "--window", str(window), "ls"], env=env(),
                             capture_output=True, text=True, encoding="utf-8", timeout=10)
        world = json.loads(out.stdout) if out.returncode == 0 else {}
        terminal = next((term.get("terminal") for space in world.get("spaces", [])
                         for tab in space.get("tabs", []) for term in tab.get("terminals", [])
                         if term.get("pane") == current.get("focused_pane")), None)
        return current, terminal
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        return {}, None


def publish_phase(phase):
    temporary = f"{ROOT}/phase.json.tmp"
    with open(temporary, "w") as f:
        json.dump(phase, f, indent=1)
    os.replace(temporary, f"{ROOT}/phase.json")

def reject_desktop_phase(phase, desktop):
    phase.update(state="unavailable", desktop_qualification=desktop,
                 done_monotonic_ns=time.monotonic_ns(), done_unix_ns=time.time_ns())
    publish_phase(phase)
    return {**unsupported(phase["scenario"], desktop["reason"]), "desktop_qualification": desktop}



def prepare_phase(name, instruction, bin, window, pid, delay, wait_for_driver, timeout,
                  expected_terminal=None, seconds=None):
    desktop_ready = desktop_state()
    if not desktop_qualified(desktop_ready):
        phase = {"scenario": name, "kind": "manual" if expected_terminal else "command",
                 "app_pid": pid, "window_id": window}
        return phase, reject_desktop_phase(phase, desktop_ready)
    current, terminal = focused_view(bin, window)
    terminal_state = None
    if expected_terminal:
        try:
            record = subprocess.run(["hc", "get", expected_terminal, "--json"], env=env(),
                                    capture_output=True, text=True, encoding="utf-8", timeout=10)
            if record.returncode == 0:
                terminal_state = json.loads(record.stdout).get("state")
        except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
            pass
    phase = {"scenario": name, "kind": "manual" if expected_terminal else "command",
             "state": "ready", "app_pid": pid, "window_id": window,
             "expected_terminal": expected_terminal, "focused_terminal": terminal,
             "expected_terminal_state": terminal_state,
             "selection": {k: current.get(k) for k in ("space", "tab", "focused_pane")},
             "ready_monotonic_ns": time.monotonic_ns(), "ready_unix_ns": time.time_ns(),
             "desktop_ready": desktop_ready,
             "duration_seconds": seconds, "instruction": instruction}
    if expected_terminal and (terminal_state != "live" or terminal != expected_terminal):
        phase["state"] = "unavailable"
        publish_phase(phase)
        reason = ("expected fixture terminal is not confirmed live" if terminal_state != "live"
                  else "expected fixture terminal is not the focused terminal before ready")
        return phase, unsupported(name, reason)
    phase["desktop_ready"] = desktop_state()
    if not desktop_qualified(phase["desktop_ready"]):
        return phase, reject_desktop_phase(phase, phase["desktop_ready"])
    publish_phase(phase)
    print(f"\nINTERACTION {name}: {instruction}", flush=True)
    if wait_for_driver:
        print('Ready: foreground the window and write {"scenario": <name>, "action": "start"} to phase-control.json.', flush=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                with open(f"{ROOT}/phase-control.json") as f:
                    control = json.load(f)
                if control.get("scenario") == name and control.get("action") == "start":
                    break
            except (OSError, ValueError):
                pass
            time.sleep(.1)
        else:
            phase.update(state="timeout", done_monotonic_ns=time.monotonic_ns(), done_unix_ns=time.time_ns())
            publish_phase(phase)
            return phase, unsupported(name, "driver did not start the phase before the timeout")
    else:
        print(f"Starting in {delay:g}s.", flush=True)
        time.sleep(delay)
    phase["desktop_after_wait"] = desktop_state()
    if not desktop_qualified(phase["desktop_after_wait"]):
        return phase, reject_desktop_phase(phase, phase["desktop_after_wait"])
    if expected_terminal:
        start_view, start_terminal = focused_view(bin, window)
        phase["focused_terminal_at_start"] = start_terminal
        phase["selection_at_start"] = {k: start_view.get(k) for k in ("space", "tab", "focused_pane")}
        if start_terminal != expected_terminal:
            phase.update(state="unavailable", done_monotonic_ns=time.monotonic_ns(), done_unix_ns=time.time_ns())
            publish_phase(phase)
            return phase, unsupported(name, "expected fixture terminal is not the focused terminal at start")
    return phase, None


def start_phase(phase, observation):
    desktop_start = observation.get("desktop_start", {"status": "unverified", "reason": "desktop start not observed"})
    phase["desktop_start"] = desktop_start
    if not desktop_qualified(desktop_start):
        return reject_desktop_phase(phase, desktop_start)
    phase.update(state="active", start_monotonic_ns=observation["start_ns"],
                 start_unix_ns=observation["wall_start_ns"])
    publish_phase(phase)
    print(f"INTERACTION {phase['scenario']}: START", flush=True)


def finish_phase(phase, row):
    desktop_end = row.get("desktop_end", {"status": "unverified", "reason": "desktop end not observed"})
    if not desktop_qualified(desktop_end):
        row.update(status="unsupported", reason=desktop_end["reason"])
    phase.update(state="done" if desktop_qualified(desktop_end) else "unavailable",
                 desktop_end=desktop_end, done_monotonic_ns=row["harness_monotonic_end_ns"],
                 done_unix_ns=row["wall_end_unix_ns"])
    publish_phase(phase)
    print(f"INTERACTION {phase['scenario']}: END", flush=True)


def manual_phase(name, instruction, bin, window, pid, index, expected_terminal, seconds, delay, wait_for_driver, timeout):
    phase, failure = prepare_phase(name, instruction, bin, window, pid, delay, wait_for_driver, timeout,
                                   expected_terminal=expected_terminal, seconds=seconds)
    if failure:
        return failure
    observation = begin_observation(pid, index)
    failure = start_phase(phase, observation)
    if failure:
        return failure
    time.sleep(seconds)
    row = {"scenario": name, "method": "externally driven; input source not attested",
           "instruction": instruction, **end_observation(observation, pid, index)}
    finish_phase(phase, row)
    return row


def command_phase(name, bin, window, pid, index, actions, delay, wait_for_driver, timeout):
    """CLI process start through ACK, separately from polling observable state."""
    phase, failure = prepare_phase(name, "Foreground the isolated window; commands run after start.",
                                   bin, window, pid, delay, wait_for_driver, timeout)
    if failure:
        return failure
    observation = begin_observation(pid, index)
    failure = start_phase(phase, observation)
    if failure:
        return failure
    acknowledgements, observed = [], []
    failures = 0
    for command, args, expected in actions:
        start = time.monotonic_ns()
        do(bin, command, args, window=window)
        ack = time.monotonic_ns()
        acknowledgements.append((ack - start) // 1000)
        if expected:
            deadline = time.monotonic() + 5
            while True:
                current = status(bin, window)
                if all(current.get(k) == v for k, v in expected.items()):
                    observed.append((time.monotonic_ns() - start) // 1000)
                    break
                if time.monotonic() >= deadline:
                    failures += 1
                    break
                time.sleep(.02)
    row = {"scenario": name, "method": "CLI process start to command acknowledgement; not input-to-screen",
           "command_ack": distribution(acknowledgements), "state_observed": distribution(observed),
           "state_observation_timeouts": failures, **end_observation(observation, pid, index)}
    finish_phase(phase, row)
    return row


def unsupported(name, reason):
    return {"scenario": name, "status": "unsupported", "reason": reason,
            "gpu_presentation": "not measured"}


def install_sprig_layout(source):
    """Copy the repository's public installer payload, never a user's app home."""
    import importlib.util
    from pathlib import Path
    source = Path(source).resolve()
    path = source / "install.py"
    if not path.is_file():
        raise RuntimeError("rowan-terminal needs --sprig-source pointing to the Sprig source directory")
    spec = importlib.util.spec_from_file_location("sprig_bench_installer", path)
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    files, _ = installer.payload(source)
    for (kind, relative), data in files.items():
        if kind == "app":
            destination = Path(APP_HOME) / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)


def stage_app_template(source, destination):
    """Stage only visual/key inputs in a disposable home; return hashes, not contents."""
    import hashlib
    from pathlib import Path
    source, destination = Path(source).resolve(), Path(destination)
    if not source.is_dir():
        raise ValueError("app template is not a directory")
    manifest = []
    extensions = {".js", ".mjs", ".json", ".svg", ".png", ".jpg", ".jpeg", ".webp",
                  ".ttf", ".otf", ".woff", ".woff2", ".css"}
    def copy_file(path, relative):
        if path.is_symlink():
            return
        data = path.read_bytes()
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        manifest.append({"path": relative.as_posix(), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    for directory in ("mods", "layouts", "themes", "fonts"):
        base = source / directory
        if base.is_symlink() or not base.is_dir():
            continue
        for root, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not (Path(root) / d).is_symlink())
            for name in sorted(files):
                path = Path(root) / name
                if path.suffix.lower() in extensions:
                    copy_file(path, path.relative_to(source))
    for name in ("keys.json", "legacy-keys.json"):
        path = source / name
        if path.is_file() and not path.is_symlink():
            copy_file(path, Path(name))
    settings = {}
    path = source / "settings.json"
    if path.is_file() and not path.is_symlink():
        data = path.read_bytes()
        raw = json.loads(data)
        if not isinstance(raw, dict):
            raise ValueError("template settings must be a JSON object")
        allowed = {"font", "font_size", "font_ligatures", "ui_font", "minimum_contrast",
                   "option_as_alt", "appearance", "theme", "colors"}
        settings = {key: value for key, value in raw.items() if key in allowed}
        manifest.append({"path": "settings.json", "bytes": len(data),
                         "sha256": hashlib.sha256(data).hexdigest(), "copied": "visual fields only"})
    return settings, manifest


def gesture_phase_observation(native, window, terminal, scenario):
    kinds = ({"selection_start", "selection_drag", "selection_end"} if scenario == "selection-large" else {"scroll"})
    cohorts = [cohort for cohort in native.get("gesture_cohorts", [])
               if terminal and cohort.get("window_id") == window and cohort.get("terminal_address") == terminal
               and cohort.get("address_attribution") == "resolved" and cohort.get("input_kind") in kinds]
    stages = [stage for cohort in cohorts for stage in cohort["stages"]]
    local = sum(stage["n"] for stage in stages if stage["stage"] == "terminal_gesture_cpu_paint")
    forwarded = sum(stage["n"] for stage in stages if stage["stage"] == "terminal_gesture_cpu_paint_after_data")
    return {"status": "observed" if local or forwarded else "unavailable",
            "local_state_cpu_paint_samples": local, "forwarded_scroll_cpu_paint_after_data_samples": forwarded,
            "details": "See native.gesture_cohorts for per-kind stages, censoring and state-version pairing.",
            "boundary": ("Affected fixture terminal CPU grid paint, not OS gesture ingress or GPU presentation. "
                         "Forwarded-scroll data is observational and may not be a reply."),
            "missing_note": "No matching samples can mean unsupported instrumentation, no matching gesture, event loss or no paint."}




def interaction_suite(bin, apps, windows, args, remote_ready, rows):
    pid, window = apps[0].pid, windows[0]
    local = do(bin, "space.new", {"name": "typing-local", "folder": ROOT,
                                  "argv": [sys.executable, "-u", "-c", ECHO]}, window=window)
    do(bin, "space.select", {"id": local["space"]}, window=window)
    if not fixture_ready(local["terminal"], "SPRIG_ECHO_READY"):
        name = ONLY if ONLY and ONLY != "typing" else "typing-local-idle"
        rows.append(unsupported(name, "local echo fixture did not become ready"))
        return

    def enabled(name):
        return not ONLY or ONLY == name or (ONLY == "typing" and name.startswith("typing-"))

    def manual(name, instruction, index=0, limitation=None, terminal=None):
        if enabled(name):
            row = manual_phase(name, instruction, bin, windows[index], apps[index].pid, index, terminal,
                               args.interaction_seconds, args.interaction_delay,
                               args.wait_for_driver, args.driver_timeout)
            row["window_id"] = windows[index]
            if limitation:
                row["limitation"] = limitation
            if name.startswith("paste") or name in ("scrollback-large", "selection-large", "kitty-graphics-scroll"):
                row["gesture_to_paint_latency"] = {"status": "unsupported",
                                                   "reason": "OS gesture ingress and GPU presentation are not independently timestamped"}
            if name in ("scrollback-large", "selection-large", "kitty-graphics-scroll"):
                row["terminal_cpu_paint_observation"] = gesture_phase_observation(
                    row.get("native", {}), windows[index], terminal, name)
            if name.startswith("paste"):
                cohorts = [cohort for cohort in row.get("native", {}).get("input_cohorts", [])
                           if terminal and cohort.get("window_id") == windows[index]
                           and cohort.get("terminal_address") == terminal
                           and cohort.get("address_attribution") == "resolved" and cohort.get("input_kind") == "paste"]
                count = sum(stage["n"] for cohort in cohorts for stage in cohort["stages"]
                            if stage["stage"] == "terminal_paste_dispatch")
                row["paste_input_observation"] = {
                    "status": "observed" if count else "unavailable", "dispatch_samples": count,
                    "details": "See the matching paste cohort in native.input_cohorts; next data is not guaranteed echo.",
                    "missing_note": "No matching sample can mean unsupported instrumentation, no paste or event loss."}
            if "native" in row and (name.startswith("typing") or name.startswith("paste")):
                stages = {s["stage"] for s in row["native"]["stages"]}
                if not stages.intersection({"gpui_keystroke_intercept", "terminal_text_commit_dispatch", "terminal_paste_dispatch"}):
                    row["input_observation"] = "no native key/text/paste dispatch events observed"
            rows.append(row)

    def commands(name, actions, index=0):
        if enabled(name):
            row = command_phase(name, bin, windows[index], apps[index].pid, index, actions,
                                args.interaction_delay, args.wait_for_driver, args.driver_timeout)
            row["window_id"] = windows[index]
            rows.append(row)

    echo_instruction = ("Focus the echo terminal and type repeated plain ASCII letters, without private text. "
                        "Do not paste; keep the window visible.")
    manual("typing-local-idle", echo_instruction, terminal=local["terminal"])
    if ONLY == "typing-local-idle":
        return

    remote = None
    if remote_ready:
        try:
            remote = do(bin, "space.new", {"name": "typing-remote", "machine": "bench-remote",
                                           "argv": [args.remote_python, "-u", "-c", ECHO]}, window=window)
            do(bin, "space.select", {"id": remote["space"]}, window=window)
            if not fixture_ready(remote["terminal"], "SPRIG_ECHO_READY"):
                remote = None
        except SystemExit:
            remote = None
    if remote:
        manual("typing-remote-idle", echo_instruction, terminal=remote["terminal"],
               limitation="First data after input is observational; unrelated terminal output cannot be excluded.")
    elif enabled("typing-remote-idle"):
        rows.append(unsupported("typing-remote-idle", "no ready isolated remote endpoint and echo fixture"))
    if ONLY == "typing-remote-idle":
        return

    # Busy output stays in other tabs while the echo fixture is selected.
    do(bin, "space.select", {"id": local["space"]}, window=window)
    busy = []
    for i in range(5):
        busy.append(do(bin, "tab.new", {"name": f"busy-{i}",
                                       "argv": [sys.executable, "-u", f"{ROOT}/agent.py"]}, window=window))
    ready_count = sum(fixture_ready(tab["terminal"], "working", timeout=5) for tab in busy)
    print(f"background streaming fixtures ready: {ready_count}/5", flush=True)
    do(bin, "tab.select", {"id": local["tab"]}, window=window)
    if ready_count == 5:
        manual("typing-local-busy", echo_instruction, terminal=local["terminal"],
               limitation="Five deterministic streaming terminals confirmed output in background tabs.")
    elif enabled("typing-local-busy"):
        rows.append(unsupported("typing-local-busy", f"only {ready_count}/5 background streams produced fixture output"))
    if ONLY == "typing-local-busy":
        return
    if remote and ready_count == 5:
        do(bin, "space.select", {"id": remote["space"]}, window=window)
        manual("typing-remote-busy", echo_instruction, terminal=remote["terminal"],
               limitation="Five confirmed local background streams; first remote data is observational, not proof of echo.")
    elif enabled("typing-remote-busy"):
        rows.append(unsupported("typing-remote-busy", "remote echo or all five background streams were not ready"))
    if ONLY in ("typing", "typing-remote-busy"):
        return

    do(bin, "space.select", {"id": local["space"]}, window=window)
    do(bin, "tab.select", {"id": local["tab"]}, window=window)
    paste_instruction = ("Replace the clipboard with the harmless text sprig-bench-paste-0123456789, "
                         "then paste into the focused echo terminal several times; never paste private text.")
    manual("paste-local", paste_instruction, terminal=local["terminal"],
           limitation="Operator supplies the fixture; paste gesture-to-paint latency, clipboard contents and GPU presentation are not independently measured.")
    if ONLY == "paste-local":
        return
    if remote:
        do(bin, "space.select", {"id": remote["space"]}, window=window)
        manual("paste-remote", paste_instruction, terminal=remote["terminal"],
               limitation="Paste gesture-to-paint is not measured; remote first data is observational, not proof of presentation.")
    elif enabled("paste-remote"):
        rows.append(unsupported("paste-remote", "no ready isolated remote endpoint and echo fixture"))
    if ONLY == "paste-remote":
        return

    do(bin, "space.select", {"id": local["space"]}, window=window)
    do(bin, "tab.select", {"id": local["tab"]}, window=window)
    measuring_creation = enabled("background-space-create")
    creation_phase = None
    if measuring_creation:
        creation_phase, failure = prepare_phase(
            "background-space-create", "Foreground the isolated window; background creation runs after start.",
            bin, window, pid, args.interaction_delay, args.wait_for_driver, args.driver_timeout)
        if failure:
            rows.append(failure)
            if ONLY == "background-space-create":
                return
            measuring_creation = False
    before = status(bin, window)
    if measuring_creation:
        observation = begin_observation(pid, 0)
        failure = start_phase(creation_phase, observation)
        if failure:
            rows.append(failure)
            if ONLY == "background-space-create":
                return
            measuring_creation = False
    started = time.monotonic_ns()
    other = do(bin, "space.new", {"name": "background-created", "folder": ROOT,
                                   "argv": [sys.executable, "-u", f"{ROOT}/reports.py", "idle"]}, window=window)
    ack_us = (time.monotonic_ns() - started) // 1000
    time.sleep(.5)
    after = status(bin, window)
    keys = ("space", "tab", "focused_pane")
    if measuring_creation:
        row = {"scenario": "background-space-create",
               "command_ack": distribution([ack_us]),
               "selection_before": {k: before.get(k) for k in keys},
               "selection_after": {k: after.get(k) for k in keys},
               "selection_preserved": all(before.get(k) == after.get(k) for k in keys),
               "method": "CLI acknowledgement and state observation, not input-to-screen",
               **end_observation(observation, pid, 0)}
        finish_phase(creation_phase, row)
        rows.append(row)
        if ONLY == "background-space-create":
            return

    preserved = all(before.get(k) == after.get(k) for k in keys)
    if preserved:
        commands("space-first-select", [("space.select", {"id": other["space"]}, {"space": other["space"]})])
    elif enabled("space-first-select"):
        rows.append(unsupported("space-first-select", "background creation changed the selected view"))
    # With --only the first-select phase was skipped; establish the warm starting view.
    do(bin, "space.select", {"id": other["space"]}, window=window)
    commands("space-warm-switch", [
        ("space.select", {"id": target}, {"space": target})
        for _ in range(args.iterations) for target in (local["space"], other["space"])])
    do(bin, "space.select", {"id": local["space"]}, window=window)
    do(bin, "tab.select", {"id": local["tab"]}, window=window)
    commands("tab-first-explicit-select", [("tab.select", {"id": busy[0]["tab"]}, {"tab": busy[0]["tab"]})])
    if enabled("tab-first-explicit-select") and rows:
        rows[-1]["limitation"] = "tab.new already showed this tab; this is its first explicit select, not a cold first paint"
    if enabled("tab-first-view-in-window") or enabled("tab-cold-first-paint"):
        saved_window1 = status(bin, window)
        name = "tab-cold-first-paint" if ONLY == "tab-cold-first-paint" else "tab-first-view-in-window"
        def cold_tab():
            if len(windows) != 2:
                return unsupported(name, "tab.new shows the tab in its creating window; a second independent window is required")
            second = windows[1]
            selection = lambda state: {k: state.get(k) for k in keys}
            original = selection(status(bin, window))
            do(bin, "space.select", {"id": other["space"]}, window=second)
            if selection(status(bin, window)) != original:
                return unsupported(name, "selecting the second window's starting workspace changed window1 selection")
            if status(bin, second).get("space") != other["space"]:
                return unsupported(name, "window2 did not select its starting workspace")

            cold = do(bin, "space.new", {"name": "cold-tabs", "folder": ROOT,
                                        "argv": [sys.executable, "-u", "-c", ECHO]}, window=window)
            if status(bin, second).get("space") != other["space"]:
                return unsupported(name, "creating the cold workspace changed window2 selection")
            do(bin, "space.select", {"id": cold["space"]}, window=window)
            if status(bin, second).get("space") != other["space"]:
                return unsupported(name, "selecting the cold workspace in window1 changed window2 selection")
            target = do(bin, "tab.new", {"name": "cold-target",
                                         "argv": [sys.executable, "-u", "-c", ECHO]}, window=window)
            if status(bin, second).get("space") != other["space"]:
                return unsupported(name, "creating the target tab changed window2 selection")
            do(bin, "tab.select", {"id": cold["tab"]}, window=window)
            first = selection(status(bin, window))
            if first["space"] != cold["space"] or first["tab"] != cold["tab"]:
                return unsupported(name, "window1 did not select the initial cold-workspace tab")
            if status(bin, second).get("space") != other["space"]:
                return unsupported(name, "selecting the initial tab in window1 changed window2 selection")
            if not (fixture_ready(cold["terminal"], "SPRIG_ECHO_READY") and
                    fixture_ready(target["terminal"], "SPRIG_ECHO_READY")):
                return unsupported(name, "cold-workspace echo fixtures did not become ready")

            do(bin, "space.select", {"id": cold["space"]}, window=second)
            current, focused = focused_view(bin, second)
            if selection(status(bin, window)) != first:
                return unsupported(name, "selecting the cold workspace in window2 changed window1 selection")
            if current.get("space") != cold["space"] or current.get("tab") != cold["tab"] or focused != cold["terminal"]:
                return unsupported(name, "window2 did not first display the initial cold-workspace terminal")
            phase, failure = prepare_phase(name, "Foreground the second isolated window; the tab selection runs after start.",
                                           bin, second, apps[1].pid, args.interaction_delay,
                                           args.wait_for_driver, args.driver_timeout)
            if failure:
                return failure
            current, focused = focused_view(bin, second)
            if (current.get("space") != cold["space"] or current.get("tab") != cold["tab"] or
                    focused != cold["terminal"] or selection(status(bin, window)) != first):
                phase.update(state="unavailable", done_monotonic_ns=time.monotonic_ns(), done_unix_ns=time.time_ns())
                publish_phase(phase)
                return unsupported(name, "window selections changed before the cold-tab command")
            observation = begin_observation(apps[1].pid, 1)
            failure = start_phase(phase, observation)
            if failure:
                return failure
            started = time.monotonic_ns()
            do(bin, "tab.select", {"id": target["tab"]}, window=second)
            ack = time.monotonic_ns()
            deadline = time.monotonic() + 5
            while True:
                current, focused = focused_view(bin, second)
                if current.get("tab") == target["tab"] and focused == target["terminal"]:
                    observed = (time.monotonic_ns() - started) // 1000
                    break
                if time.monotonic() >= deadline:
                    observed = None
                    break
                time.sleep(.02)
            after = selection(status(bin, window))
            row = {"scenario": name, "window_id": second,
                   "method": "CLI process start to command acknowledgement; not input-to-screen",
                   "command_ack": distribution([(ack - started) // 1000]),
                   "state_observed": distribution([] if observed is None else [observed]),
                   "state_observation_timeouts": int(observed is None),
                   **end_observation(observation, apps[1].pid, 1)}
            finish_phase(phase, row)
            if row.get("status") == "unsupported":
                return row
            # Constructor labels can be retried on queue pressure. Wait for
            # the next drop report before assessing terminal-view history.
            time.sleep(1.2)
            events = read_events(event_path(1), 0)
            labels = [e for e in events if e.get("type") == "metadata" and e.get("stage") == "terminal_label"
                      and e.get("window_id") == second and isinstance(e.get("data"), dict)]
            initial_labels = [e for e in labels if e["data"].get("label") == cold["terminal"]]
            target_labels = [e for e in labels if e["data"].get("label") == target["terminal"]]
            starts = [e for e in events if e.get("type") == "event" and e.get("stage") == "command_dispatch_start"
                      and e.get("window_id") == second and e.get("interaction_id") is not None
                      and e.get("timestamp_us") is not None]
            # The phase offset separates earlier commands; native timestamps
            # determine whether attachment preceded the selected command.
            phase_events = read_events(event_path(1), observation["offset"], row["event_end_offset"])
            phase_starts = [e for e in phase_events if e in starts]
            paints = {e.get("interaction_id") for e in phase_events if e.get("stage") == "command_window_cpu_paint_after_sync"}
            command_painted = len(phase_starts) == 1 and phase_starts[0]["interaction_id"] in paints
            valid_labels = all(type(e.get("timestamp_us")) is int and type(e.get("terminal_view_id")) is int
                               for e in initial_labels + target_labels)
            view_status = "unknown"
            if command_painted and valid_labels and target_labels:
                if min(e["timestamp_us"] for e in target_labels) < phase_starts[0]["timestamp_us"]:
                    view_status = "preinitialized"
                elif (initial_labels and min(e["timestamp_us"] for e in initial_labels) < phase_starts[0]["timestamp_us"]
                      and not any(e.get("stage") == "event_samples_dropped" for e in events)):
                    view_status = "first_construction_after_selection"
            evidence = {"window1_selection_before": first, "window1_selection_after": after,
                        "window2_initial_terminal": cold["terminal"], "window2_target_terminal": target["terminal"],
                        "initial_terminal_labels": initial_labels, "target_terminal_labels": target_labels,
                        "phase_command_starts": phase_starts}
            if after != first or observed is None or not command_painted:
                result = unsupported(name, "window independence, target selection, or command CPU paint could not be established")
                result["evidence"] = evidence
                return result
            row["selection_evidence"] = evidence
            row["terminal_view_status"] = view_status
            row["cache_status"] = "unknown"
            row["limitation"] = ("First explicitly selected view in window2; constructor metadata does not establish other cache state. "
                                 "Command CPU paint is not terminal-specific or GPU presentation.")
            return row
        result = cold_tab()
        if enabled("tab-first-view-in-window"):
            rows.append(result)
        if enabled("tab-cold-first-paint"):
            if result.get("status") == "unsupported":
                cold_result = {**result, "scenario": "tab-cold-first-paint"}
            elif result["terminal_view_status"] != "first_construction_after_selection":
                cold_result = unsupported("tab-cold-first-paint", "target's first terminal-view construction after selection could not be established")
                cold_result["evidence"] = result["selection_evidence"]
                cold_result["terminal_view_status"] = result["terminal_view_status"]
            else:
                cold_result = {**result, "scenario": "tab-cold-first-paint"}
                cold_result["limitation"] = ("First terminal-view construction in window2 followed selection dispatch; "
                                             "other caches are not measured. Command CPU paint is not terminal-specific or GPU presentation.")
            rows.append(cold_result)
        if saved_window1.get("space") is not None and saved_window1.get("tab") is not None:
            do(bin, "space.select", {"id": saved_window1["space"]}, window=window)
            do(bin, "tab.select", {"id": saved_window1["tab"]}, window=window)
    do(bin, "tab.select", {"id": busy[0]["tab"]}, window=window)
    commands("tab-warm-switch", [
        ("tab.select", {"id": target}, {"tab": target})
        for _ in range(args.iterations) for target in (local["tab"], busy[0]["tab"])])
    if len(windows) == 2:
        do(bin, "space.select", {"id": local["space"]}, window=windows[1])
        commands("second-window-space-warm-switch", [
            ("space.select", {"id": target}, {"space": target})
            for _ in range(args.iterations) for target in (other["space"], local["space"])], index=1)

    do(bin, "tab.select", {"id": local["tab"]}, window=window)
    do(bin, "pane.split", {"direction": "right", "argv": [sys.executable, "-u", f"{ROOT}/reports.py", "idle"]}, window=window)
    commands("pane-resize", [("pane.resize", {"direction": direction}, None)
                             for _ in range(args.iterations) for direction in ("left", "right")])
    if enabled("pane-resize") and rows:
        rows[-1]["limitation"] = "pane geometry and GPU presentation are not exposed as state confirmation"

    transcript = do(bin, "tab.new", {"name": "large-transcript",
                                      "argv": [sys.executable, "-u", "-c", TRANSCRIPT]}, window=window)
    if fixture_ready(transcript["terminal"], "SPRIG_TRANSCRIPT_READY"):
        limitation = ("Gesture input is externally driven; native affected-terminal CPU paint is not OS ingress or GPU presentation.")
        manual("scrollback-large", "Scroll through the 12,000-line transcript and back.", limitation=limitation, terminal=transcript["terminal"])
        manual("selection-large", "Select text across the large transcript with the mouse.", limitation=limitation, terminal=transcript["terminal"])
    else:
        for name in ("scrollback-large", "selection-large"):
            if enabled(name):
                rows.append(unsupported(name, "large transcript fixture did not become ready"))
    graphics = do(bin, "tab.new", {"name": "kitty-graphics",
                                    "argv": [sys.executable, "-u", "-c", KITTY]}, window=window)
    if fixture_ready(graphics["terminal"], "SPRIG_KITTY_READY"):
        manual("kitty-graphics-scroll", "Scroll the deterministic Kitty image transcript and back.", terminal=graphics["terminal"],
               limitation="Fixture emitted Kitty graphics, but image rendering and GPU presentation are not independently verified.")
    elif enabled("kitty-graphics-scroll"):
        rows.append(unsupported("kitty-graphics-scroll", "Kitty fixture did not become ready"))

    if enabled("gpu-presentation"):
        rows.append(unsupported("gpu-presentation", "GPU presentation and compositor scanout have no measurement hook"))


def failed_window_startup(apps, logs, private):
    """Expose only exit status and allowlisted log markers, never private log text."""
    markers = (("cannot claim a window slot", "window_slot_claim_failed"),
               ("cannot inspect window", "window_slot_inspection_failed"),
               ("os error 10050", "os_error_10050"))
    for index, process in enumerate(apps):
        code = process.poll()
        if code is None:
            continue
        text = ""
        try:
            with open(logs[index].name, "rb") as log:
                log.seek(0, os.SEEK_END)
                log.seek(max(0, log.tell() - 65536))
                text = log.read(65536).decode("utf-8", "replace").lower()
        except (OSError, IndexError, AttributeError):
            pass
        return {"scenario": "window-startup", "status": "failed", "window_index": index + 1,
                "pid": process.pid, "exit_code": code,
                "diagnostics": [name for marker, name in markers if marker in text],
                "log_retention": "private template log not retained" if private else "app log retained"}
    return None




def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bin", default=os.path.join(HERE, "..", "target", "release", "herdr-app.exe" if sys.platform == "win32" else "herdr-app"))
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--zoom", type=float, default=1.0)
    ap.add_argument("--set", choices=["all", "spinners"], default="all",
                    help="spinners: many spaces of idle agents, one agent working on screen")
    ap.add_argument("--only", help="measure only this scenario, e.g. spinners+stream")
    ap.add_argument("--interactions", action="store_true", help="run the operator-driven interaction suite instead of aggregate scenarios")
    ap.add_argument("--events", action="store_true", help="capture opt-in native events and per-view summaries for aggregate scenarios")
    ap.add_argument("--desktop-check", action="store_true",
                    help="report desktop qualification without starting an app or core")
    ap.add_argument("--interaction-seconds", type=float, default=30, help="duration of each operator-driven phase")
    ap.add_argument("--interaction-delay", type=float, default=5, help="seconds to focus the isolated window before each phase")
    ap.add_argument("--wait-for-driver", action="store_true", help="wait for phase-control.json before each manual or command phase")
    ap.add_argument("--driver-timeout", type=float, default=180, help="maximum seconds to wait for each driver start")
    ap.add_argument("--iterations", type=int, default=10, help="switch/resize repetitions per direction")
    ap.add_argument("--window-count", type=int, choices=(1, 2), default=1)
    ap.add_argument("--layout", choices=("main", "terminals", "win98", "rowan-terminal"), default="main")
    ap.add_argument("--sprig-source", default=os.path.join(HERE, "..", "sprig"),
                    help="Sprig source tree for rowan-terminal, not an installed personal app home")
    ap.add_argument("--app-template", help="installed app home to stage visual/key files in a disposable home; artifacts keep hashes only")
    ap.add_argument("--remote-target", help="opt-in SSH target for a new, uniquely named remote hc session")
    ap.add_argument("--remote-python", default="python3", help="Python executable on the remote Unix endpoint")
    a = ap.parse_args()
    if a.seconds <= 0:
        ap.error("--seconds must be positive")
    if a.interaction_seconds <= 0 or a.interaction_delay < 0 or a.iterations <= 0 or a.driver_timeout <= 0:
        ap.error("interaction duration, iterations and driver timeout must be positive; delay must be nonnegative")
    if not a.interactions and (a.window_count != 1 or a.remote_target):
        ap.error("--window-count 2 and --remote-target require --interactions")
    if a.remote_target and (a.remote_target.startswith("-") or any(c.isspace() or c in ":,/" for c in a.remote_target)):
        ap.error("--remote-target must be one SSH host or config alias (use an alias for a custom port)")
    preflight = desktop_state()
    if a.desktop_check:
        print(json.dumps(preflight))
        if not desktop_qualified(preflight):
            sys.exit(1)
        return
    if not desktop_qualified(preflight):
        sys.exit(f"bench: unsupported: {preflight['reason']}")
    global ONLY, ROOT, APP_HOME, SESSION, EVENTS
    ONLY, EVENTS = a.only, a.interactions or a.events
    bin = os.path.abspath(a.bin)

    ROOT = tempfile.mkdtemp(prefix="herdr-app-bench-", dir=None if sys.platform == "win32" else "/var/tmp")
    SESSION = "hb" + os.path.basename(ROOT)[-6:]
    print(f"bench: {ROOT}", flush=True)
    metadata = dict(vars(a), bin=bin, python=sys.executable, platform=sys.platform, session=SESSION)
    metadata["remote_target"] = "provided (not recorded)" if a.remote_target else None
    metadata["app_template"] = "provided (not recorded)" if a.app_template else None
    with open(f"{ROOT}/run.json", "w") as f:
        json.dump(metadata, f, indent=1)
    APP_HOME = (tempfile.mkdtemp(prefix="sprig-bench-private-") if a.app_template else f"{ROOT}/home")
    if not a.app_template:
        os.makedirs(APP_HOME)
    try:
        settings = {}
        if a.app_template:
            settings, manifest = stage_app_template(a.app_template, APP_HOME)
            with open(f"{ROOT}/template-manifest.json", "w") as f:
                json.dump(manifest, f, indent=1)
        elif a.layout == "rowan-terminal":
            install_sprig_layout(a.sprig_source)
        settings["zoom"] = a.zoom
        if a.interactions or a.app_template:
            settings["telemetry"] = False
        with open(f"{APP_HOME}/shared.json", "w") as f:
            json.dump({"frame.welcomed": True, "layout": a.layout}, f)
        with open(f"{APP_HOME}/settings.json", "w") as f:
            json.dump(settings, f)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        if a.app_template:
            shutil.rmtree(APP_HOME)
        sys.exit(f"bench: could not stage layout/template ({type(error).__name__})")
    with open(f"{ROOT}/agent.py", "w") as f:
        f.write(AGENT)
    with open(f"{ROOT}/reports.py", "w") as f:
        f.write(REPORTS)
    with open(f"{ROOT}/tui.py", "w") as f:
        f.write(TUI)
    agent = [sys.executable, "-u", f"{ROOT}/agent.py"]
    tui = [sys.executable, "-u", f"{ROOT}/tui.py"]
    reports = lambda state: [sys.executable, "-u", f"{ROOT}/reports.py", state]

    # A private template can cause app logs to contain personal settings. Keep
    # those logs only in the transient home, never in the retained artifacts.
    log_dir = APP_HOME if a.app_template else ROOT
    log = open(f"{log_dir}/app.log", "w")
    app = awake = remote_session = None
    core_attempted = False
    apps, extra_logs, rows = [], [], []
    def check_window_startup():
        failure = failed_window_startup(apps, [log, *extra_logs], bool(a.app_template))
        if failure:
            rows.append(failure)
            retention = "; private template logs not retained" if a.app_template else "; app logs retained"
            sys.exit(f"bench: isolated window {failure['window_index']} exited before ready "
                     f"(code {failure['exit_code']}); sanitized diagnostics in results.json{retention}")
    try:
        preflight = desktop_state()
        if not desktop_qualified(preflight):
            rows.append(unsupported("desktop-qualification", preflight["reason"]))
            sys.exit(f"bench: unsupported: {preflight['reason']}")
        core_attempted = True
        core = subprocess.run(["hc", "server", "start"], env=env(), capture_output=True, text=True, encoding="utf-8")
        if core.returncode:
            sys.exit(f"bench: core startup failed: {core.stdout}{core.stderr}")
        remote_ready = False
        if a.remote_target:
            preflight = desktop_state()
            if not desktop_qualified(preflight):
                rows.append(unsupported("desktop-qualification", preflight["reason"]))
                sys.exit(f"bench: unsupported: {preflight['reason']}")
            import secrets
            remote_session = "hb" + secrets.token_hex(12)
            with open(f"{ROOT}/remote-session.json", "w") as f:
                json.dump({"session": remote_session, "target": "operator-supplied (not recorded)"}, f, indent=1)
            # --session prevents this benchmark from connecting to the remote default core.
            try:
                remote = subprocess.run(["hc", "machine", "add", a.remote_target, "--name", "bench-remote",
                                         "--session", remote_session], env=env(), capture_output=True,
                                        text=True, encoding="utf-8", timeout=45, stdin=subprocess.DEVNULL)
                remote_ready = remote.returncode == 0
            except subprocess.TimeoutExpired:
                remote_ready = False
            print(f"remote fixture: {'configured' if remote_ready else 'unavailable'}; "
                  f"isolated session {remote_session} will be cleaned up", flush=True)
        preflight = desktop_state()
        if not desktop_qualified(preflight):
            rows.append(unsupported("desktop-qualification", preflight["reason"]))
            sys.exit(f"bench: unsupported: {preflight['reason']}")
        app = subprocess.Popen([bin], env=env(), stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        apps.append(app)
        print(f"app pid: {app.pid}", flush=True)
        if shutil.which("caffeinate"):  # the display must stay on, or nothing is drawn
            awake = subprocess.Popen(["caffeinate", "-d", "-w", str(app.pid)])
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            check_window_startup()
            try:
                ready = subprocess.run([bin, "status"], env=env(), capture_output=True, timeout=2)
                if ready.returncode == 0:
                    break
            except subprocess.TimeoutExpired:
                pass
            time.sleep(0.2)
        else:
            check_window_startup()
            if a.app_template:
                sys.exit("bench: the app didn't come up; its private template log is not retained")
            sys.exit("bench: the app didn't come up; see " + ROOT + "/app.log")
        if not a.interactions and (a.app_template or a.layout != "main"):
            try:
                profile = json.loads(ready.stdout)
                actual_layout = profile.get("layout_name") or profile.get("layout")
            except (ValueError, AttributeError):
                sys.exit("bench: cannot verify the selected layout from window status")
            public_fields = ("window_id", "pid", "active", "zoom", "font_size", "ui_font_size")
            fingerprint = {key: profile.get(key) for key in public_fields}
            fingerprint["layout_name"] = actual_layout
            with open(f"{ROOT}/window-fingerprint.json", "w") as f:
                json.dump([fingerprint], f, indent=1)
            if actual_layout != a.layout:
                sys.exit("bench: requested layout did not become active; see window-fingerprint.json")
        if a.interactions:
            if a.window_count == 2:
                preflight = desktop_state()
                if not desktop_qualified(preflight):
                    rows.append(unsupported("desktop-qualification", preflight["reason"]))
                    sys.exit(f"bench: unsupported: {preflight['reason']}")
                extra_log = open(f"{log_dir}/app-window-2.log", "w")
                extra_logs.append(extra_log)
                second_env = env()
                second_env["HERDR_APP_BENCH"] = event_path(1)
                second = subprocess.Popen([bin], env=second_env, stdin=subprocess.DEVNULL,
                                          stdout=extra_log, stderr=extra_log)
                apps.append(second)
            deadline = time.monotonic() + 30
            windows = []
            while time.monotonic() < deadline:
                check_window_startup()
                out = subprocess.run([bin, "windows"], env=env(), capture_output=True, text=True, encoding="utf-8", timeout=10)
                if out.returncode == 0:
                    listed = json.loads(out.stdout)
                    by_pid = {entry.get("pid"): entry.get("window_id") for entry in listed}
                    if all(p.pid in by_pid and by_pid[p.pid] is not None for p in apps):
                        windows = [by_pid[p.pid] for p in apps]
                        break
                time.sleep(.2)
            if len(windows) != len(apps):
                check_window_startup()
                retention = "private template logs are not retained" if a.app_template else "see app logs"
                sys.exit(f"bench: isolated windows did not become available; {retention}")
            print(f"isolated windows: {windows}", flush=True)
            profiles = [status(bin, window) for window in windows]
            public_fields = ("window_id", "pid", "active", "layout_name", "zoom", "font_size", "ui_font_size")
            with open(f"{ROOT}/window-fingerprint.json", "w") as f:
                json.dump([{k: profile.get(k) for k in public_fields} for profile in profiles], f, indent=1)
            deadline = time.monotonic() + 3
            while True:
                native_metadata = {}
                for index in range(len(windows)):
                    path = event_path(index)
                    native_metadata[os.path.basename(path)] = [
                        row for row in read_events(path, 0) if row.get("type") in ("clock", "fingerprint")]
                if all({"clock", "fingerprint"} <= {row["type"] for row in entries}
                       for entries in native_metadata.values()) or time.monotonic() >= deadline:
                    break
                time.sleep(.1)
            with open(f"{ROOT}/native-metadata.json", "w") as f:
                json.dump(native_metadata, f, indent=1)
            if any(profile.get("layout_name") != a.layout for profile in profiles):
                rows.append(unsupported("layout", "requested layout did not become active; see window-fingerprint.json"))
                return
            interaction_suite(bin, apps, windows, a, remote_ready, rows)
            if a.only and not any(row.get("scenario") == a.only or
                                  (a.only == "typing" and row.get("scenario", "").startswith("typing-")) for row in rows):
                rows.append(unsupported(a.only, "unknown scenario or it requires --window-count 2"))
            return

        if a.set == "spinners":
            for i in range(10):
                created = do(bin, "space.new", {"name": f"idle{i}", "folder": ROOT, "argv": reports("idle")})
                do(bin, "space.select", {"id": created["space"]})
                do(bin, "tab.new", {"argv": reports("idle")})
            created = do(bin, "space.new", {"name": "bench", "folder": ROOT, "argv": reports("idle")})
            do(bin, "space.select", {"id": created["space"]})
            rows.append(measure("all-idle", app.pid, a.seconds, a.sample))
            do(bin, "tab.new", {"name": "quiet", "argv": reports("quiet")})
            rows.append(measure("spinners", app.pid, a.seconds, a.sample))
            do(bin, "tab.new", {"name": "tui", "argv": tui})
            rows.append(measure("spinners+tui", app.pid, a.seconds, a.sample))
            do(bin, "tab.new", {"name": "stream", "argv": agent})
            rows.append(measure("spinners+stream", app.pid, a.seconds, a.sample))
            do(bin, "tab.new", {"name": "title", "argv": reports("title")})
            rows.append(measure("spinners+title", app.pid, a.seconds, a.sample))
            return
        created = do(bin, "space.new", {"name": "bench", "folder": ROOT})
        do(bin, "space.select", {"id": created["space"]})
        rows.append(measure("idle-shell", app.pid, a.seconds, a.sample))
        for layout in ("terminals", "win98", "main"):
            do(bin, "layout.switch", {"name": layout})
            rows.append(measure(f"idle-{layout}", app.pid, a.seconds, a.sample))
        if a.layout != "main":
            do(bin, "layout.switch", {"name": a.layout})
        do(bin, "tab.new", {"name": "agent", "argv": agent})
        rows.append(measure("agent", app.pid, a.seconds, a.sample))
        do(bin, "tab.new", {"name": "tui", "argv": tui})
        rows.append(measure("tui", app.pid, a.seconds, a.sample))
        do(bin, "tab.new", {"name": "four", "argv": agent})
        do(bin, "pane.split", {"direction": "right", "argv": tui})
        do(bin, "pane.split", {"direction": "down", "argv": agent})
        do(bin, "pane.split", {"direction": "down"})
        rows.append(measure("four-panes", app.pid, a.seconds, a.sample))
        # Busy terminals elsewhere, an idle shell on screen.
        do(bin, "tab.select", {"index": 1})
        rows.append(measure("idle-busy-bg", app.pid, a.seconds, a.sample))
        # Ten agents streaming (seven more), one of them on screen.
        for i in range(7):
            do(bin, "tab.new", {"name": f"ten{i}", "argv": agent})
        rows.append(measure("ten-agents", app.pid, a.seconds, a.sample))
    finally:
        try:
            with open(f"{ROOT}/results.json", "w") as f:
                json.dump(rows, f, indent=1)
            for process in reversed(apps):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            for extra_log in extra_logs:
                extra_log.close()
            log.close()
            if awake:
                awake.terminate()
                awake.wait()
            cleanup = {}
            if core_attempted:
                try:
                    cleanup["local_terminals"] = end_terminals(local_only=a.interactions)
                except (OSError, ValueError) as error:
                    cleanup["local_terminals"] = {"error": type(error).__name__}
                try:
                    stop = subprocess.run(["hc", "server", "stop"], env=env(), capture_output=True)
                    cleanup["local_core_stop_returncode"] = stop.returncode
                except OSError as error:
                    cleanup["local_core_stop_error"] = type(error).__name__
            if remote_session is not None:
                cleanup["remote"] = cleanup_remote(a.remote_target, remote_session, a.remote_python)
            if a.interactions:
                with open(f"{ROOT}/cleanup.json", "w") as f:
                    json.dump(cleanup, f, indent=1)
            print(f"results: {ROOT}/results.json", flush=True)
        finally:
            if a.app_template:
                shutil.rmtree(APP_HOME)


if __name__ == "__main__":
    main()
