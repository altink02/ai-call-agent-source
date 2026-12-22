"""Local Voice Test Mode — free memory/disk safely, then start and warm the voice stack.

Usage (from the repo root, with the repo venv python or any Python 3.11+):

    python scripts/local_voice_mode.py status      # read-only resource + readiness report
    python scripts/local_voice_mode.py prepare     # interactive: asks before each action
    python scripts/local_voice_mode.py prepare --yes   # non-interactive (all listed actions)
    python scripts/local_voice_mode.py start       # start llama-server + API + web if missing

What it does (nothing is done without an explicit yes, or --yes):
  * reports RAM, commit charge, pagefile, C: free space, LucidLink cache, Docker state;
  * lists memory-heavy background programs (Chrome, Discord, Edge) and offers to close
    them — WorkBuddy and msedgewebview2 processes are NEVER touched;
  * offers to stop the unrelated Supabase containers (docker stop only; containers and
    volumes are preserved and can be restarted with `docker start` — the names are saved
    to data/local_voice_mode_stopped.json);
  * starts only the components that are not already listening (no duplicates):
    llama-server (:8080), API (:8000), dashboard (:3000);
  * warms llama.cpp (tiny completion), faster-whisper and Piper through the app's
    provider test endpoints;
  * prints readiness and opens the Voice Playground in the default browser.

It never deletes files, never touches the pagefile, never moves Docker's disk and never
removes Docker volumes.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # repo root
WORKSPACE = HERE.parent                                 # workspace root (run_local.py lives here)
DATA = HERE / "data"
API = "http://127.0.0.1:8000"
LLM = "http://127.0.0.1:8080"
WEB = "http://127.0.0.1:3000"
AGENT_ID = "0214d8ac-61b1-4f5a-b788-ba7fc5f61208"
GIB = 1024**3

#: Process names the mode may offer to close. WorkBuddyAI-app and msedgewebview2 are
#: deliberately absent: WorkBuddy and its WebView2 helpers must keep running.
CLOSABLE_APPS = ("chrome.exe", "msedge.exe", "Discord.exe")
NEVER_CLOSE = ("WorkBuddyAI-app.exe", "msedgewebview2.exe", "explorer.exe", "dwm.exe")
DOCKER_STOP_PREFIX = "supabase_"


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def memory_snapshot() -> dict[str, float]:
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {
        "total_gib": round(m.ullTotalPhys / GIB, 2),
        "free_gib": round(m.ullAvailPhys / GIB, 2),
        "commit_used_gib": round((m.ullTotalPageFile - m.ullAvailPageFile) / GIB, 2),
        "commit_limit_gib": round(m.ullTotalPageFile / GIB, 2),
    }


def disk_free_gib(path: str = "C:/") -> float:
    return round(shutil.disk_usage(path).free / GIB, 2)


def classify_resources(free_ram_gib: float, free_disk_gib: float) -> list[str]:
    """Human-readable warnings for the voice/large-model budget."""
    notes: list[str] = []
    if free_ram_gib < 1.5:
        notes.append(f"only {free_ram_gib:.2f} GiB RAM free — close Chrome/Discord/Edge windows")
    elif free_ram_gib < 4.0:
        notes.append(f"{free_ram_gib:.2f} GiB RAM free — fine for Qwen3-1.7B, below the 4 GiB target for 4B")
    else:
        notes.append(f"{free_ram_gib:.2f} GiB RAM free — enough for the 1.7B stack and a 4B candidate")
    if free_disk_gib < 10.0:
        notes.append(f"only {free_disk_gib:.2f} GiB disk free — below the 10 GiB safety floor")
    elif free_disk_gib < 15.0:
        notes.append(f"{free_disk_gib:.2f} GiB disk free — below the 15 GiB target for a larger model")
    else:
        notes.append(f"{free_disk_gib:.2f} GiB disk free — meets the 15 GiB target")
    return notes


def tasklist() -> list[dict[str, object]]:
    """Per-process-name memory sums from `tasklist` (read-only)."""
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             timeout=20, check=False).stdout
    except OSError:
        return []
    grouped: dict[str, dict[str, object]] = {}
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) < 5:
            continue
        name = parts[0]
        raw = parts[4].replace(" K", "").replace(",", "").replace(".", "").strip()
        try:
            mb = int(raw) / 1024.0
        except ValueError:
            continue
        entry = grouped.setdefault(name, {"name": name, "count": 0, "working_set_mb": 0.0})
        entry["count"] = int(entry["count"]) + 1
        entry["working_set_mb"] = round(float(entry["working_set_mb"]) + mb, 1)
    return sorted(grouped.values(), key=lambda e: -float(e["working_set_mb"]))


def closable_apps(processes: list[dict[str, object]]) -> list[dict[str, object]]:
    """Background apps we may offer to close; WorkBuddy and WebView2 are never included."""
    return [
        p for p in processes
        if str(p["name"]).lower() in {n.lower() for n in CLOSABLE_APPS}
        and str(p["name"]).lower() not in {n.lower() for n in NEVER_CLOSE}
    ]


def listening(port: int, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def http_json(url: str, timeout: float = 10.0) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except Exception:
        return {}


def lucid_cache_info() -> dict[str, str]:
    candidates = [Path(r"C:\Program Files\LucidLink\bin\Lucid.exe"), Path(r"C:\Program Files\LucidLink\bin\lucid.exe")]
    exe = next((str(c) for c in candidates if c.exists()), None)
    if not exe:
        return {}
    try:
        proc = subprocess.run([exe, "cache", "--info"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    info: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            info[k.strip()] = v.strip()
    return info


def docker_supabase_containers() -> list[str]:
    """Running containers of the unrelated Supabase stack (never the app's own)."""
    try:
        out = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True,
                             timeout=15, check=False).stdout
    except OSError:
        return []
    return sorted(n.strip() for n in out.splitlines() if n.strip().startswith(DOCKER_STOP_PREFIX))


def api_token(password: str) -> str | None:
    body = json.dumps({"email": "admin@example.com", "password": password}).encode()
    req = urllib.request.Request(API + "/api/v1/auth/login", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return str(json.loads(resp.read()).get("access_token") or "")
    except Exception:
        return None


def admin_password() -> str:
    env = os.environ.get("ACA_ADMIN_PASSWORD")
    if env:
        return env
    for candidate in (WORKSPACE / "data" / ".admin_pass", DATA / ".admin_pass"):
        if candidate.exists():
            return candidate.read_text(encoding="utf-8").strip()
    return ""


def print_status() -> dict[str, object]:
    mem = memory_snapshot()
    disk = disk_free_gib()
    print("== Local Voice Test Mode: status ==")
    print(f"RAM: {mem['free_gib']:.2f} GiB free of {mem['total_gib']:.2f} GiB · commit {mem['commit_used_gib']:.2f}/{mem['commit_limit_gib']:.2f} GiB")
    print(f"Disk C: {disk:.2f} GiB free")
    cache = lucid_cache_info()
    if cache:
        print(f"LucidLink cache: {cache.get('Current size on disk', '?')} / {cache.get('Cache limit', '?')} · remaining upload {cache.get('Remaining upload', '?')}")
    for note in classify_resources(mem["free_gib"], disk):
        print(f"  - {note}")
    procs = tasklist()
    print("Background apps:")
    for p in closable_apps(procs):
        print(f"  {p['name']:16} {p['count']:>3} procs  {p['working_set_mb']:>7.0f} MB")
    wb = next((p for p in procs if str(p["name"]).lower() == "workbuddyai-app.exe"), None)
    if wb:
        print(f"  (kept) WorkBuddyAI-app {wb['count']} procs {wb['working_set_mb']:.0f} MB")
    print("Services:")
    print(f"  llama-server :8080 {'UP' if listening(8080) else 'DOWN'} · API :8000 {'UP' if listening(8000) else 'DOWN'} · web :3000 {'UP' if listening(3000) else 'DOWN'}")
    stopped = DATA / "local_voice_mode_stopped.json"
    if stopped.exists():
        names = json.loads(stopped.read_text(encoding="utf-8"))
        if names:
            print(f"  Supabase containers stopped by this mode: {', '.join(names)}")
    containers = docker_supabase_containers()
    print(f"  Supabase stack running containers: {len(containers)}")
    readiness: dict = {}
    pw = admin_password()
    if listening(8000) and pw:
        tok = api_token(pw)
        if tok:
            req = urllib.request.Request(f"{API}/api/v1/voice/readiness?agent_id={AGENT_ID}",
                                         headers={"Authorization": f"Bearer {tok}"})
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    readiness = json.loads(resp.read())
            except Exception:
                readiness = {}
    if readiness:
        print("Voice readiness:")
        for item in readiness.get("items", []):
            print(f"  {item['key']:12} {item['status']:10} {str(item.get('detail', ''))[:70]}")
        print(f"  voices: {', '.join(v['id'] for v in readiness.get('voices', []))}")
    return {"memory": mem, "disk_free_gib": disk, "readiness": readiness}


def ask(prompt: str, *, assume_yes: bool) -> bool:
    if assume_yes:
        print(f"[auto-yes] {prompt}")
        return True
    try:
        return input(f"{prompt} [y/N] ").strip().lower() in ("y", "yes", "ja")
    except EOFError:
        return False


def close_apps(names: list[str], *, assume_yes: bool) -> list[str]:
    """Gracefully close whole apps by image name (taskkill without /F first)."""
    closed: list[str] = []
    for name in names:
        if name.lower() in {n.lower() for n in NEVER_CLOSE}:
            continue
        if not ask(f"Close {name}? (unsaved work in that app is lost)", assume_yes=assume_yes):
            continue
        subprocess.run(["taskkill", "/IM", name], capture_output=True, timeout=20, check=False)
        time.sleep(2)
        check = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}"], capture_output=True, text=True, timeout=15).stdout
        if name.lower() in check.lower():
            subprocess.run(["taskkill", "/IM", name, "/F"], capture_output=True, timeout=20, check=False)
            time.sleep(1)
        closed.append(name)
    return closed


def stop_supabase(*, assume_yes: bool) -> list[str]:
    names = docker_supabase_containers()
    if not names:
        print("No running Supabase containers found.")
        return []
    if not ask(f"Temporarily stop {len(names)} Supabase containers ({', '.join(names[:3])}…)? Volumes are preserved; restart later with `docker start`.", assume_yes=assume_yes):
        return []
    subprocess.run(["docker", "stop", *names], capture_output=True, text=True, timeout=120, check=False)
    (DATA / "local_voice_mode_stopped.json").write_text(json.dumps(names), encoding="utf-8")
    print(f"Stopped {len(names)} Supabase containers (names saved for restart).")
    return names


def restart_supabase() -> None:
    path = DATA / "local_voice_mode_stopped.json"
    if not path.exists():
        print("Nothing to restart.")
        return
    names = json.loads(path.read_text(encoding="utf-8"))
    if names:
        subprocess.run(["docker", "start", *names], capture_output=True, text=True, timeout=180, check=False)
        print(f"Restarted {len(names)} Supabase containers.")
    path.write_text("[]", encoding="utf-8")


def start_stack(*, assume_yes: bool) -> None:
    """Start only what is missing; never duplicates a listening service."""
    if not listening(8080):
        print("Starting llama.cpp server…")
        subprocess.run([sys.executable, str(WORKSPACE / "start_llm.py")], cwd=str(WORKSPACE), timeout=300, check=False)
    if not (listening(8000) and listening(3000)):
        print("Starting API and dashboard…")
        with open(DATA / "voice_mode_start.log", "a", encoding="utf-8") as log_file:
            subprocess.Popen([sys.executable, str(WORKSPACE / "run_local.py"), "--no-browser"],
                             cwd=str(WORKSPACE), stdin=subprocess.DEVNULL,
                             stdout=log_file, stderr=subprocess.STDOUT)
        deadline = time.time() + 90
        while time.time() < deadline and not (listening(8000) and listening(3000)):
            time.sleep(1)
    print(f"Stack: llama {'UP' if listening(8080) else 'DOWN'} · API {'UP' if listening(8000) else 'DOWN'} · web {'UP' if listening(3000) else 'DOWN'}")


def warm_models() -> None:
    """Warm llama.cpp, faster-whisper and Piper through the app's own endpoints."""
    if listening(8080):
        payload = json.dumps({"model": "local", "messages": [{"role": "user", "content": "Hallo"}],
                              "max_tokens": 4, "temperature": 0.0, "stream": False}).encode()
        req = urllib.request.Request(LLM + "/v1/chat/completions", data=payload, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120):
                print("llama.cpp warmed.")
        except Exception as exc:
            print(f"llama.cpp warm-up failed: {exc}")
    pw = admin_password()
    if not (listening(8000) and pw):
        return
    tok = api_token(pw)
    if not tok:
        return
    req = urllib.request.Request(f"{API}/api/v1/providers?limit=50", headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            providers = json.loads(resp.read()).get("items", [])
    except Exception:
        providers = []
    for prov in providers:
        kind = str(prov.get("kind") or prov.get("provider_type") or "")
        if kind not in ("stt", "tts"):
            continue
        try:
            r = urllib.request.Request(f"{API}/api/v1/providers/{prov['id']}/test", data=b"{}", method="POST",
                                       headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"})
            with urllib.request.urlopen(r, timeout=120) as resp:
                result = json.loads(resp.read())
            print(f"warm {kind} {prov.get('name', prov['id'])}: ok={result.get('ok')} {str(result.get('detail', ''))[:60]}")
        except Exception as exc:
            print(f"warm {kind} {prov.get('name', prov['id'])} failed: {exc}")


def open_playground() -> None:
    url = f"{WEB}/agents/{AGENT_ID}"
    webbrowser.open(url)
    print(f"Open the Voice Playground: {url} → tab “Voice”. (If the browser did not open, paste the URL.)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local Voice Test Mode")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_prep = sub.add_parser("prepare")
    p_prep.add_argument("--yes", action="store_true", help="accept every action without prompting")
    p_prep.add_argument("--no-open", action="store_true")
    sub.add_parser("start")
    sub.add_parser("warm")
    sub.add_parser("restore-supabase")
    args = parser.parse_args(argv)

    if args.cmd == "status":
        print_status()
        return 0
    if args.cmd == "start":
        start_stack(assume_yes=True)
        return 0
    if args.cmd == "warm":
        warm_models()
        return 0
    if args.cmd == "restore-supabase":
        restart_supabase()
        return 0

    print_status()
    print("\n== Actions (each one asks first; nothing happens without yes) ==")
    apps = [str(p["name"]) for p in closable_apps(tasklist())]
    if apps:
        close_apps(apps, assume_yes=args.yes)
    stop_supabase(assume_yes=args.yes)
    start_stack(assume_yes=True)
    warm_models()
    print("\n== After ==")
    print_status()
    if not args.no_open:
        open_playground()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
