"""Starts the GPU worker and the web app, opens the browser, and stops both together."""
import ctypes
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "logs"
APP_URL = "http://127.0.0.1:8000"
SERVICES = [
    ("GPU worker", ROOT / "gpu_worker" / "server.py", 8001, "/health", "worker.log"),
    ("Web app", ROOT / "backend" / "main.py", 8000, "/status", "backend.log"),
]


def stop_children_with_us():
    """Put this process in a Windows job that kills its children when it ends.

    Without it, closing the window abruptly could leave the GPU worker running
    and holding on to video memory.
    """
    if os.name != "nt":
        return
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("Basic", BasicLimits), ("IoCounters", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    limits = ExtendedLimits()
    limits.Basic.LimitFlags = 0x2000 | 0x0800  # kill on close; allow explicit breakaway (the browser)
    job = kernel.CreateJobObjectW(None, None)  # the handle stays open until we exit
    ok = job and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    if not (ok and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        print("Note: if the studio is closed abruptly, its services may need closing in Task Manager.")


def open_browser():
    if "--no-browser" in sys.argv:
        return
    try:
        # Started outside our job, so closing the studio never closes the browser.
        subprocess.Popen(["cmd", "/c", "start", "", APP_URL],
                         creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB | subprocess.CREATE_NO_WINDOW)
    except (OSError, AttributeError):
        webbrowser.open(APP_URL)


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def answers(port: int, path: str) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as reply:
            return reply.status == 200
    except OSError:
        return False


def tail(log: Path, lines: int = 15) -> str:
    return "\n".join(log.read_text("utf-8", "replace").splitlines()[-lines:])


def main() -> int:
    if all(answers(port, path) for _, _, port, path, _ in SERVICES):
        print("The studio is already running. Opening it in your browser.")
        open_browser()
        return 0
    for name, _, port, _, _ in SERVICES:
        if port_in_use(port):
            print(f"Port {port} is already in use, so the {name} can't start.")
            print("Close the other studio window (or whatever program is using it) and try again.")
            return 1

    stop_children_with_us()
    LOGS.mkdir(exist_ok=True)
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
    running = []
    try:
        for name, script, port, path, log_name in SERVICES:
            log = LOGS / log_name
            print(f"Starting {name}...", flush=True)
            with open(log, "w", encoding="utf-8") as out:
                process = subprocess.Popen([sys.executable, str(script)], cwd=script.parent, env=env,
                                           stdout=out, stderr=subprocess.STDOUT)
            running.append((name, process, log))
            deadline = time.time() + 60
            while not answers(port, path):
                if process.poll() is not None or time.time() > deadline:
                    print(f"\nThe {name} didn't start. Last lines of {log}:\n\n{tail(log)}")
                    return 1
                time.sleep(0.4)

        open_browser()
        print(f"\n  Studio:  {APP_URL}")
        print("  The AI keeps loading for a few seconds; the light at the top of the page turns green when it's ready.")
        print("  Keep this window open. Press Ctrl+C to stop the studio.\n", flush=True)
        while True:
            for name, process, log in running:
                if process.poll() is not None:
                    print(f"The {name} stopped unexpectedly. Last lines of {log}:\n\n{tail(log)}")
                    return 1
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopping the studio...")
        return 0
    finally:
        for _, process, _ in running:
            process.terminate()
        for _, process, _ in running:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    sys.exit(main())
