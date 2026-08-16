import os
import re
import json
import uuid
import time
import shutil
import datetime as dt
import subprocess
import platform
import webbrowser
from pathlib import Path
from threading import Lock

from flask import Flask, render_template, request, jsonify, send_from_directory

BASE = Path(__file__).resolve().parent
VAULT = BASE / "vault"
SKILLS = BASE / "skills"
RAW = VAULT / "raw"
WIKI = VAULT / "wiki"
OUTPUTS = VAULT / "outputs"
SCREENSHOTS = VAULT / "screenshots"
PERMISSIONS_FILE = BASE / "permissions.json"

for p in (RAW, WIKI, OUTPUTS, SCREENSHOTS, SKILLS):
    p.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

# -----------------------------------------------------------------------------
# Permission system
# -----------------------------------------------------------------------------

PERMISSION_LABELS = {
    "browser": "Browser control",
    "apps": "Application launching",
    "files_read": "Read files",
    "files_write": "Create/edit files",
    "files_delete": "Delete files",
    "terminal": "Terminal commands",
    "screen": "Screenshots",
    "keyboard": "Keyboard automation",
    "mouse": "Mouse automation",
    "voice": "Microphone / local voice",
    "clipboard": "Clipboard access",
    "web_search": "Web search",
    "malware_scan": "Malware scan / Windows Defender",
}

perm_lock = Lock()
pending_permissions = {}


def load_permissions():
    if PERMISSIONS_FILE.exists():
        try:
            return json.loads(PERMISSIONS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {k: False for k in PERMISSION_LABELS}


permissions = load_permissions()
one_time_grants = set()


def save_permissions():
    with perm_lock:
        PERMISSIONS_FILE.write_text(
            json.dumps(permissions, indent=2), encoding="utf-8"
        )


def permission_granted(capability):
    return bool(permissions.get(capability, False) or capability in one_time_grants)


def require_permission(capability, description, details=None):
    """Return None if allowed; otherwise return a confirmation payload."""
    if permission_granted(capability):
        return None

    request_id = uuid.uuid4().hex
    pending_permissions[request_id] = {
        "capability": capability,
        "description": description,
        "details": details or {},
        "created": time.time(),
    }
    return {
        "ok": False,
        "requires_confirmation": True,
        "request_id": request_id,
        "capability": capability,
        "permission": PERMISSION_LABELS.get(capability, capability),
        "description": description,
        "details": details or {},
    }


def consume_permission(request_id, allow, remember=False):
    item = pending_permissions.pop(request_id, None)
    if not item:
        return None, {"ok": False, "error": "Permission request expired or not found."}

    capability = item["capability"]
    if allow and remember:
        permissions[capability] = True
        save_permissions()

    return item, None


# -----------------------------------------------------------------------------
# Markdown vault
# -----------------------------------------------------------------------------

def safe_name(name):
    name = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(name).strip())
    return name[:100] or "note"


def write_note(title, body, folder=RAW):
    ts = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = folder / f"{ts}_{safe_name(title)}.md"
    path.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
    return path.name


def all_notes():
    notes = []
    for folder in (RAW, WIKI, OUTPUTS, SCREENSHOTS):
        for p in sorted(folder.glob("*.md"), reverse=True):
            notes.append({
                "name": p.name,
                "folder": folder.name,
                "path": str(p.relative_to(VAULT)),
                "title": p.stem.split("_", 2)[-1].replace("-", " "),
                "content": p.read_text(encoding="utf-8", errors="ignore")[:1000],
            })
    return notes


def graph_data():
    nodes, edges = [], []
    notes = all_notes()
    for n in notes:
        nodes.append({"id": n["path"], "label": n["title"], "group": n["folder"]})
    for n in notes:
        path = VAULT / n["path"]
        text = path.read_text(encoding="utf-8", errors="ignore")
        for target in re.findall(r"\[\[([^\]]+)\]\]", text):
            match = next(
                (x for x in notes if x["title"].lower() == target.lower() or x["name"] == target),
                None,
            )
            if match:
                edges.append({"source": n["path"], "target": match["path"]})
    return {"nodes": nodes, "edges": edges}


# -----------------------------------------------------------------------------
# System helpers
# -----------------------------------------------------------------------------

def system_vitals():
    try:
        import psutil
        return {
            "cpu": psutil.cpu_percent(interval=0.1),
            "memory": psutil.virtual_memory().percent,
            "disk": psutil.disk_usage(str(BASE)).percent,
        }
    except Exception:
        return {"cpu": 0, "memory": 0, "disk": 0}


def windows_only():
    return platform.system().lower() == "windows"


# -----------------------------------------------------------------------------
# Browser and web search
# -----------------------------------------------------------------------------

ALIASES = {
    "chatgpt": "https://chatgpt.com/",
    "openai": "https://openai.com/",
    "google": "https://www.google.com/",
    "github": "https://github.com/",
    "youtube": "https://www.youtube.com/",
    "gmail": "https://mail.google.com/",
    "linkedin": "https://www.linkedin.com/",
}


def normalize_url(site):
    site = site.strip()
    if site.lower() in ALIASES:
        return ALIASES[site.lower()]
    if site.startswith(("http://", "https://")):
        return site
    if "." in site and " " not in site:
        return "https://" + site
    return None


def browser_open(url):
    result = require_permission(
        "browser",
        f"Open {url} in the default browser.",
        {"url": url},
    )
    if result:
        return result
    try:
        ok = webbrowser.open(url, new=2)
        return {"ok": bool(ok), "answer": f"Opened {url} in your default browser."}
    except Exception as e:
        return {"ok": False, "answer": f"Browser error: {e}"}


def web_search(query):
    query = query.strip()
    result = require_permission(
        "web_search",
        f"Search the web for: {query}",
        {"query": query},
    )
    if result:
        return result
    url = "https://www.google.com/search?q=" + web_search_quote(query)
    return browser_open(url)


def web_search_quote(q):
    from urllib.parse import quote_plus
    return quote_plus(q)


# -----------------------------------------------------------------------------
# Application launcher / tool & file resolver

APP_CACHE = {}

COMMON_APP_DIRS = [
    Path(os.environ.get("ProgramFiles", r"C:\\Program Files")),
    Path(os.environ.get("ProgramFiles(x86)", r"C:\\Program Files (x86)")),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps",
    Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
]

KNOWN_EXECUTABLES = {
    "obs": ["obs64.exe", "obs32.exe"],
    "obs studio": ["obs64.exe", "obs32.exe"],
    "notepad": ["notepad.exe"],
    "notepad++": ["notepad++.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "windows terminal": ["wt.exe"],
    "terminal": ["wt.exe", "powershell.exe", "cmd.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "vscode": ["code.exe"],
    "visual studio code": ["code.exe"],
}


def _norm_name(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def _powershell_start_apps():
    """Read Windows Start-menu registered apps without crawling the whole disk."""
    if not windows_only():
        return {}
    try:
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            return {}
        proc = subprocess.run(
            [ps, "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        data = json.loads(proc.stdout)
        if isinstance(data, dict):
            data = [data]
        result = {}
        for item in data:
            name = item.get("Name", "")
            appid = item.get("AppID", "")
            if name and appid:
                result[_norm_name(name)] = appid
        return result
    except Exception:
        return {}


def _search_executable_dirs(names):
    wanted = {_norm_name(Path(n).stem): n for n in names}
    candidates = []
    for base in COMMON_APP_DIRS:
        if not base or not str(base) or not base.exists():
            continue
        # Only inspect a few directory levels; this is much faster than a full C:\ scan.
        try:
            for path in base.rglob("*.exe"):
                stem = _norm_name(path.stem)
                if stem in wanted:
                    candidates.append(str(path))
                    if len(candidates) >= 8:
                        return candidates
        except (PermissionError, OSError):
            continue
    return candidates


def find_windows_app(name):
    """Resolve friendly app names to real executables or Start-menu entries."""
    raw = str(name).strip().strip('"')
    normalized = _norm_name(raw)
    if normalized in APP_CACHE:
        return APP_CACHE[normalized]

    # Exact path.
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if os.path.exists(expanded):
        APP_CACHE[normalized] = expanded
        return expanded

    # PATH lookup.
    for candidate in (raw, raw + ".exe" if not raw.lower().endswith(".exe") else raw):
        exe = shutil.which(candidate)
        if exe:
            APP_CACHE[normalized] = exe
            return exe

    # Friendly aliases.
    names = KNOWN_EXECUTABLES.get(normalized, [])
    if not names and normalized.endswith(" studio"):
        names = KNOWN_EXECUTABLES.get(normalized[:-7].strip(), [])

    for exe_name in names:
        exe = shutil.which(exe_name)
        if exe:
            APP_CACHE[normalized] = exe
            return exe

    # Windows Start menu registered apps.
    start_apps = _powershell_start_apps()
    if normalized in start_apps:
        APP_CACHE[normalized] = start_apps[normalized]
        return start_apps[normalized]

    # Fuzzy Start-menu name match.
    for app_name, app_id in start_apps.items():
        if normalized and (normalized in app_name or app_name in normalized):
            APP_CACHE[normalized] = app_id
            return app_id

    # Targeted executable search for known apps.
    if names:
        found = _search_executable_dirs(names)
        if found:
            APP_CACHE[normalized] = found[0]
            return found[0]

    # Generic executable search by requested name in common program folders.
    if raw.lower().endswith(".exe") or len(normalized.split()) <= 3:
        target_names = [raw if raw.lower().endswith(".exe") else raw + ".exe"]
        found = _search_executable_dirs(target_names)
        if found:
            APP_CACHE[normalized] = found[0]
            return found[0]

    return None


def launch_app(target):
    result = require_permission(
        "apps",
        f"Launch application or file: {target}",
        {"target": target},
    )
    if result:
        return result

    try:
        resolved = find_windows_app(target)
        if not resolved:
            return {
                "ok": False,
                "answer": (
                    f"Could not find '{target}'. I searched PATH, Windows Start apps, "
                    "and common application folders. Try 'find tool " + target + "'."
                ),
            }
        if windows_only():
            # os.startfile handles .lnk, registered Start-menu entries, documents, and URLs.
            if isinstance(resolved, str) and os.path.exists(resolved):
                os.startfile(resolved)
            else:
                # Start-menu AppID / URI fallback.
                subprocess.Popen(["explorer.exe", str(resolved)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            subprocess.Popen([resolved])
        return {"ok": True, "answer": f"Launched {target} → {resolved}."}
    except Exception as e:
        return {"ok": False, "answer": f"Could not launch '{target}' (resolved as {resolved!r}): {e}"}


def find_files(query, root=None, max_results=100):
    """Find files/tools by name without requiring the user to know the exact path."""
    query_norm = _norm_name(query)
    root_path = Path(root).resolve() if root else None
    results = []

    # First search common app locations for executable/tool requests.
    if not root_path:
        aliases = KNOWN_EXECUTABLES.get(query_norm, [])
        names = aliases or [query if query.lower().endswith(".exe") else query + ".exe"]
        results.extend(_search_executable_dirs(names))

    # Then perform a bounded file search.
    roots = [root_path] if root_path else [Path.home() / "Desktop", Path.home() / "Downloads", Path.home() / "Documents"]
    for base in roots:
        if not base or not base.exists():
            continue
        try:
            for pth in base.rglob("*"):
                if len(results) >= max_results:
                    break
                if not pth.is_file():
                    continue
                n = _norm_name(pth.name)
                if query_norm in n or n in query_norm:
                    results.append(str(pth))
        except (PermissionError, OSError):
            continue

    # de-duplicate while preserving order
    unique = list(dict.fromkeys(results))[:max_results]
    return unique


def resolve_tool_or_file(query):
    results = find_files(query)
    if results:
        lines = [f"{i+1}. {x}" for i, x in enumerate(results)]
        return {"ok": True, "answer": f"Found {len(results)} matching tool/file(s):\n" + "\n".join(lines)}
    return {"ok": False, "answer": f"I couldn't find a matching tool or file for '{query}' in common Windows locations."}


# File manager
# -----------------------------------------------------------------------------

def safe_path(user_path):
    p = Path(os.path.expandvars(os.path.expanduser(user_path))).resolve()
    return p


def read_file(path_text):
    result = require_permission(
        "files_read",
        f"Read file: {path_text}",
        {"path": path_text},
    )
    if result:
        return result
    try:
        p = safe_path(path_text)
        if not p.is_file():
            return {"ok": False, "answer": f"File not found: {p}"}
        text = p.read_text(encoding="utf-8", errors="replace")
        return {"ok": True, "answer": text[:30000]}
    except Exception as e:
        return {"ok": False, "answer": f"Read error: {e}"}


def write_file(path_text, content):
    result = require_permission(
        "files_write",
        f"Create or overwrite file: {path_text}",
        {"path": path_text, "size": len(content)},
    )
    if result:
        return result
    try:
        p = safe_path(path_text)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"ok": True, "answer": f"Saved {p}."}
    except Exception as e:
        return {"ok": False, "answer": f"Write error: {e}"}


def list_files(path_text):
    result = require_permission(
        "files_read",
        f"List files in: {path_text}",
        {"path": path_text},
    )
    if result:
        return result
    try:
        p = safe_path(path_text or ".")
        if not p.is_dir():
            return {"ok": False, "answer": f"Directory not found: {p}"}
        rows = []
        for item in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:500]:
            rows.append(("DIR " if item.is_dir() else "FILE") + "  " + item.name)
        return {"ok": True, "answer": "\n".join(rows) or "(empty directory)"}
    except Exception as e:
        return {"ok": False, "answer": f"List error: {e}"}


def move_file(src, dst):
    result = require_permission(
        "files_write",
        f"Move/rename '{src}' to '{dst}'.",
        {"source": src, "destination": dst},
    )
    if result:
        return result
    try:
        s, d = safe_path(src), safe_path(dst)
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
        return {"ok": True, "answer": f"Moved {s} → {d}."}
    except Exception as e:
        return {"ok": False, "answer": f"Move error: {e}"}


def delete_file(path_text):
    result = require_permission(
        "files_delete",
        f"PERMANENTLY delete: {path_text}",
        {"path": path_text, "dangerous": True},
    )
    if result:
        return result
    try:
        p = safe_path(path_text)
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
        else:
            return {"ok": False, "answer": f"Not found: {p}"}
        return {"ok": True, "answer": f"Deleted {p}."}
    except Exception as e:
        return {"ok": False, "answer": f"Delete error: {e}"}


# -----------------------------------------------------------------------------
# Malware scanning / Windows Defender
# -----------------------------------------------------------------------------

def malware_scan(scan_target="full"):
    """Use Microsoft Defender when available. Full scan means the system-wide Defender scan."""
    description = "Scan the Windows system for malware using Microsoft Defender."
    details = {"scan": scan_target, "engine": "Microsoft Defender"}
    result = require_permission("malware_scan", description, details)
    if result:
        return result

    if not windows_only():
        return {"ok": False, "answer": "The built-in Windows Defender scanner is only available on Windows."}

    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        return {"ok": False, "answer": "PowerShell was not found. Windows Defender scanning requires PowerShell."}

    try:
        if scan_target == "full":
            command = "Start-MpScan -ScanType FullScan"
            label = "full system scan"
        else:
            target = str(safe_path(scan_target))
            command = "Start-MpScan -ScanPath " + json.dumps(target)
            label = f"scan of {target}"

        proc = subprocess.run(
            [ps, "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=60 * 60 * 8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if proc.returncode == 0:
            return {"ok": True, "answer": f"Microsoft Defender {label} started/completed successfully.\n{output[-12000:]}"}
        return {"ok": False, "answer": f"Microsoft Defender returned exit code {proc.returncode}.\n{output[-12000:]}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "answer": "The Defender scan is still running or exceeded the JARVIS wait limit. Check Windows Security for the scan status."}
    except Exception as e:
        return {"ok": False, "answer": f"Malware scan error: {e}"}


# -----------------------------------------------------------------------------
# Terminal
# -----------------------------------------------------------------------------

def run_terminal(command_text):
    result = require_permission(
        "terminal",
        f"Execute this terminal command:\n{command_text}",
        {"command": command_text, "dangerous": True},
    )
    if result:
        return result

    try:
        proc = subprocess.run(
            command_text,
            shell=True,
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(BASE),
        )
        output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        return {
            "ok": proc.returncode == 0,
            "answer": f"Exit code: {proc.returncode}\n{output.strip()[:30000]}",
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "answer": "Command timed out after 120 seconds."}
    except Exception as e:
        return {"ok": False, "answer": f"Terminal error: {e}"}


# -----------------------------------------------------------------------------
# Screenshot / keyboard / mouse
# -----------------------------------------------------------------------------

def take_screenshot():
    result = require_permission(
        "screen",
        "Capture a screenshot of the current desktop.",
        {"destination": str(SCREENSHOTS)},
    )
    if result:
        return result
    try:
        import pyautogui
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        path = SCREENSHOTS / f"desktop_{stamp}.png"
        pyautogui.screenshot().save(path)
        return {"ok": True, "answer": f"Screenshot saved to {path}."}
    except Exception as e:
        return {"ok": False, "answer": f"Screenshot error: {e}. Install pyautogui."}


def keyboard_action(action, text="", key=""):
    result = require_permission(
        "keyboard",
        f"Control the keyboard: {action}",
        {"action": action, "text": text, "key": key, "dangerous": True},
    )
    if result:
        return result
    try:
        import pyautogui
        if action == "type":
            pyautogui.write(text, interval=0.01)
        elif action == "press":
            pyautogui.press(key)
        elif action == "hotkey":
            keys = [x.strip() for x in text.split("+") if x.strip()]
            pyautogui.hotkey(*keys)
        else:
            return {"ok": False, "answer": "Unknown keyboard action."}
        return {"ok": True, "answer": "Keyboard action completed."}
    except Exception as e:
        return {"ok": False, "answer": f"Keyboard error: {e}"}


def mouse_action(action, x=None, y=None, button="left"):
    result = require_permission(
        "mouse",
        f"Control the mouse: {action} at ({x}, {y}).",
        {"action": action, "x": x, "y": y, "button": button, "dangerous": True},
    )
    if result:
        return result
    try:
        import pyautogui
        if action == "move":
            pyautogui.moveTo(int(x), int(y), duration=0.2)
        elif action == "click":
            pyautogui.click(int(x), int(y), button=button)
        elif action == "double_click":
            pyautogui.doubleClick(int(x), int(y), button=button)
        else:
            return {"ok": False, "answer": "Unknown mouse action."}
        return {"ok": True, "answer": "Mouse action completed."}
    except Exception as e:
        return {"ok": False, "answer": f"Mouse error: {e}"}


# -----------------------------------------------------------------------------
# Local voice
# -----------------------------------------------------------------------------

def speak_local(text):
    result = require_permission(
        "voice",
        "Use the local text-to-speech engine to speak the answer.",
        {"text": text[:500]},
    )
    if result:
        return result
    try:
        import pyttsx3
        engine = pyttsx3.init()
        engine.say(text)
        engine.runAndWait()
        engine.stop()
        return {"ok": True, "answer": "Spoken locally."}
    except Exception as e:
        return {"ok": False, "answer": f"Local TTS error: {e}"}


def local_transcribe_wav(path):
    try:
        from faster_whisper import WhisperModel
        model_name = os.getenv("JARVIS_WHISPER_MODEL", "base.en")
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
        segments, _ = model.transcribe(str(path), vad_filter=True)
        text = " ".join(s.text.strip() for s in segments).strip()
        return {"ok": True, "text": text}
    except ImportError:
        return {"ok": False, "error": "faster-whisper is not installed. Browser STT remains available as a fallback."}
    except Exception as e:
        return {"ok": False, "error": f"Local STT error: {e}"}



# -----------------------------------------------------------------------------
# Windows system intelligence (read-only)
# -----------------------------------------------------------------------------

def gpu_info():
    info=[]
    nvidia = shutil.which("nvidia-smi")
    if nvidia:
        try:
            q=("--query-gpu=name,utilization.gpu,utilization.memory,memory.total,memory.used,temperature.gpu,driver_version,"
               "power.draw,power.limit --format=csv,noheader,nounits")
            proc=subprocess.run([nvidia,*q.split()],capture_output=True,text=True,timeout=5,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            for line in proc.stdout.strip().splitlines():
                vals=[x.strip() for x in line.split(',')]
                if len(vals)>=9:
                    info.append({"name":vals[0],"utilization":vals[1],"memory_utilization":vals[2],"memory_total_mb":vals[3],
                                 "memory_used_mb":vals[4],"temperature_c":vals[5],"driver":vals[6],"power_w":vals[7],"power_limit_w":vals[8],"source":"nvidia-smi"})
        except Exception:
            pass
    return info

def system_intelligence():
    data={"platform":platform.platform(),"hostname":platform.node(),"processor":platform.processor(),
          "python":platform.python_version(),"cpu":{},"memory":{},"disk":{},"battery":None,"gpu":gpu_info(),"uptime_seconds":None}
    try:
        import psutil
        data["cpu"]={"usage_percent":psutil.cpu_percent(interval=0.2),"cores_physical":psutil.cpu_count(logical=False),
                     "cores_logical":psutil.cpu_count(logical=True),"frequency_mhz":None}
        try:
            f=psutil.cpu_freq(); data["cpu"]["frequency_mhz"]=round(f.current,1) if f else None
        except Exception: pass
        vm=psutil.virtual_memory(); data["memory"]={"usage_percent":vm.percent,"total_gb":round(vm.total/2**30,2),
                                                      "used_gb":round(vm.used/2**30,2),"available_gb":round(vm.available/2**30,2)}
        disks=[]
        for part in psutil.disk_partitions(all=False):
            try:
                u=psutil.disk_usage(part.mountpoint)
                disks.append({"device":part.device,"mountpoint":part.mountpoint,"fstype":part.fstype,"usage_percent":u.percent,
                              "total_gb":round(u.total/2**30,2),"used_gb":round(u.used/2**30,2),"free_gb":round(u.free/2**30,2)})
            except (PermissionError,OSError): pass
        data["disk"]=disks
        try:
            b=psutil.sensors_battery()
            if b: data["battery"]={"percent":b.percent,"plugged":b.power_plugged,"secs_left":b.secsleft}
        except Exception: pass
        try:
            data["uptime_seconds"]=int(dt.datetime.now().timestamp()-psutil.boot_time())
        except Exception: pass
    except Exception as e:
        data["error"]=str(e)
    return data

def process_list(limit=30):
    rows=[]
    try:
        import psutil
        for proc in psutil.process_iter(["pid","name","username","memory_info"]):
            try:
                mi=proc.info.get("memory_info")
                rows.append({"pid":proc.info["pid"],"name":proc.info.get("name") or "",
                             "user":proc.info.get("username") or "","memory_mb":round((mi.rss if mi else 0)/2**20,1)})
            except (psutil.NoSuchProcess,psutil.AccessDenied): pass
        rows.sort(key=lambda x:x["memory_mb"],reverse=True)
    except Exception: pass
    return rows[:limit]

# -----------------------------------------------------------------------------
# Command parser
# -----------------------------------------------------------------------------

def command_to_action(cmd):
    low = cmd.lower().strip()

    if low in ("help", "?"):
        return {"ok": True, "answer": HELP_TEXT}

    if low in ("metrics", "system"):
        return {"ok": True, "answer": json.dumps(system_vitals(), indent=2)}

    if low in ("pc status", "computer status", "system status", "hardware", "hardware info", "my pc", "pc info", "task manager", "task manager all"):
        return {"ok": True, "answer": json.dumps(system_intelligence(), indent=2)}

    if low in ("battery", "battery status", "battery percentage", "battery percent"):
        d=system_intelligence(); b=d.get("battery")
        return {"ok": True, "answer": json.dumps(b if b else {"message":"Battery information is unavailable on this device."}, indent=2)}

    if low in ("gpu", "gpu status", "gpu usage", "gpu load"):
        return {"ok": True, "answer": json.dumps(system_intelligence().get("gpu", []), indent=2)}

    if low in ("cpu", "cpu status", "cpu usage", "cpu load"):
        return {"ok": True, "answer": json.dumps(system_intelligence().get("cpu", {}), indent=2)}

    if low in ("ram", "memory", "memory status", "ram usage"):
        return {"ok": True, "answer": json.dumps(system_intelligence().get("memory", {}), indent=2)}

    if low in ("disk", "disk status", "storage"):
        return {"ok": True, "answer": json.dumps(system_intelligence().get("disk", []), indent=2)}

    if low in ("processes", "running processes", "process list", "show processes"):
        return {"ok": True, "answer": json.dumps(process_list(50), indent=2)}

    if low == "inbox":
        return {"ok": True, "answer": "Inbox module is local-demo ready. Add your mail provider adapter when needed."}

    if low == "trends":
        return {"ok": True, "answer": "Trends module is ready. Use 'search web for <query>' to open a live search."}

    if low == "plan":
        body = "Top 3 priorities:\n1. Review today's tasks\n2. Ship one portfolio improvement\n3. Log results in the vault"
        write_note("Daily Plan", body, WIKI)
        return {"ok": True, "answer": body}

    if low == "vault":
        return {"ok": True, "answer": f"Vault contains {len(all_notes())} Markdown notes."}

    if low == "review":
        return {"ok": True, "answer": "Close the day: review completed work, capture lessons, and queue tomorrow's first task."}

    if low.startswith("remember "):
        text = cmd[9:].strip()
        name = write_note("Memory", text, RAW)
        return {"ok": True, "answer": f"Remembered locally in vault/raw/{name}."}

    if low.startswith("open "):
        site = re.sub(r"\s+(on\s+the\s+browser|in\s+the\s+browser|in\s+browser)$", "", cmd[5:].strip(), flags=re.I)
        url = normalize_url(site)
        if url:
            return browser_open(url)
        return launch_app(site)

    if low.startswith("browse "):
        site = cmd[7:].strip()
        url = normalize_url(site)
        return browser_open(url) if url else {"ok": False, "answer": f"Not a valid website: {site}"}

    if low.startswith("search web for "):
        return web_search(cmd[15:].strip())

    if low.startswith("google "):
        return web_search(cmd[7:].strip())

    if low.startswith("find tool "):
        return resolve_tool_or_file(cmd[10:].strip())

    if low.startswith("find file "):
        return resolve_tool_or_file(cmd[10:].strip())

    # Natural-language tool/file finder: users do not need to say
    # "tool" or "file". Example: "find OBS studio".
    if low.startswith("find "):
        query = cmd[5:].strip()
        if query:
            return resolve_tool_or_file(query)

    # Common natural-language aliases for launching a resolved app/file.
    # This is additive: the existing launch/start-app handlers remain intact.
    if low.startswith("run ") and not low.startswith("run command "):
        target = cmd[4:].strip()
        if target:
            return launch_app(target)

    # Normalize a few common speech-to-text misspellings before malware
    # intent matching (e.g. "sytem" / "mawlare").
    intent_low = (
        low.replace("sytem", "system")
           .replace("mawlare", "malware")
           .replace("malwere", "malware")
           .replace("malwar", "malware")
    )

    malware_phrases = (
        "scan all the files of the system for the malware",
        "scan all the files of the system for malware",
        "scan all files of the system for malware",
        "scan all files of the system for the malware",
        "scan all files for malware",
        "scan all the files for malware",
        "scan all files on my pc for malware",
        "scan all files on the pc for malware",
        "scan all files on my computer for malware",
        "scan the system for malware",
        "scan my pc for malware",
        "scan my computer for malware",
        "full malware scan",
        "full system malware scan",
        "full pc malware scan",
        "scan for malware",
    )
    if any(phrase in intent_low for phrase in malware_phrases):
        return malware_scan("full")

    # Flexible natural-language fallback for a full system malware scan.
    if (
        intent_low.startswith("scan ")
        and "malware" in intent_low
        and ("system" in intent_low or "pc" in intent_low or "computer" in intent_low)
        and ("file" in intent_low or "files" in intent_low)
    ):
        return malware_scan("full")

    mscan = re.match(r"^(?:scan|check)\s+(?:the\s+)?(?:file|folder|directory|path)\s+(.+?)\s+for\s+malware$", low)
    if mscan:
        return malware_scan(mscan.group(1).strip())

    if low.startswith("launch "):
        return launch_app(cmd[7:].strip())

    if low.startswith("start app "):
        return launch_app(cmd[10:].strip())

    if low.startswith("list files "):
        return list_files(cmd[11:].strip() or ".")

    if low.startswith("read file "):
        return read_file(cmd[10:].strip())

    if low.startswith("write file "):
        # Syntax: write file C:\\path\\file.txt :: content
        payload = cmd[11:].strip()
        if " :: " not in payload:
            return {"ok": False, "answer": "Use: write file <path> :: <content>"}
        path, content = payload.split(" :: ", 1)
        return write_file(path, content)

    if low.startswith("move file "):
        payload = cmd[11:].strip()
        if " -> " not in payload:
            return {"ok": False, "answer": "Use: move file <source> -> <destination>"}
        src, dst = payload.split(" -> ", 1)
        return move_file(src.strip(), dst.strip())

    if low.startswith("delete file "):
        return delete_file(cmd[12:].strip())

    if low.startswith("terminal "):
        return run_terminal(cmd[9:].strip())

    if low.startswith("run command "):
        return run_terminal(cmd[12:].strip())

    if low == "screenshot" or low == "take screenshot":
        return take_screenshot()

    if low.startswith("type "):
        return keyboard_action("type", text=cmd[5:])

    if low.startswith("press "):
        return keyboard_action("press", key=cmd[6:].strip())

    if low.startswith("hotkey "):
        return keyboard_action("hotkey", text=cmd[7:].strip())

    m = re.match(r"^mouse\s+(move|click|double_click)\s+(\d+)\s+(\d+)(?:\s+(left|right|middle))?$", low)
    if m:
        return mouse_action(m.group(1), int(m.group(2)), int(m.group(3)), m.group(4) or "left")

    if low.startswith("speak "):
        return speak_local(cmd[6:].strip())

    if low.startswith("ask "):
        return {"ok": True, "answer": local_answer(cmd[4:].strip())}

    return {"ok": False, "answer": f"No matching skill for: {cmd}\nTry 'help'."}


HELP_TEXT = """JARVIS command deck

Browser:
  open chatgpt on the browser
  open google
  browse example.com
  search web for Python Flask

Apps / tool finder:
  launch notepad
  launch OBS Studio
  open calc
  find tool OBS Studio
  find file report.pdf

Files:
  list files C:\\Users\\YourName\\Desktop
  read file C:\\path\\file.txt
  write file C:\\path\\file.txt :: hello
  move file C:\\a.txt -> C:\\b.txt
  delete file C:\\old.txt

Computer control:
  screenshot
  type hello world
  press enter
  hotkey ctrl+c
  mouse click 500 300
  mouse move 500 300

Terminal:
  terminal whoami
  terminal python --version

Malware protection:
  scan all files of the system for malware
  full malware scan
  scan file C:\\path\\file.exe for malware

Memory:
  remember <text>
  vault
  plan

Voice:
  speak <text>
  ask <question>

Every privileged action is blocked until you Allow it. You can optionally remember an Allow decision per capability."""


def local_answer(question):
    if shutil.which("ollama"):
        try:
            import urllib.request
            payload = json.dumps({
                "model": os.getenv("JARVIS_MODEL", "llama3.2"),
                "prompt": question,
                "stream": False,
            }).encode()
            req = urllib.request.Request(
                "http://127.0.0.1:11434/api/generate",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode()).get("response", "No response.")
        except Exception as e:
            return f"Local model unavailable: {e}"
    return "Local model is not configured. Install Ollama and a local model, then use 'ask <question>'."


# -----------------------------------------------------------------------------
# Routes
# -----------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.get("/api/vitals")
def vitals():
    return jsonify(system_vitals())


@app.get("/api/notes")
def notes():
    return jsonify(all_notes())


@app.get("/api/graph")
def graph():
    return jsonify(graph_data())


@app.get("/api/system")
def system_info_api():
    return jsonify(system_intelligence())


@app.get("/api/processes")
def processes_api():
    return jsonify({"processes": process_list(100)})


@app.get("/api/platform")
def platform_info():
    return jsonify({
        "os": platform.system(),
        "release": platform.release(),
        "python": platform.python_version(),
        "windows": windows_only(),
    })


@app.get("/api/permissions")
def get_permissions():
    return jsonify({
        "permissions": permissions,
        "labels": PERMISSION_LABELS,
    })


@app.post("/api/permissions/reset")
def reset_permissions():
    global permissions
    permissions = {k: False for k in PERMISSION_LABELS}
    save_permissions()
    return jsonify({"ok": True, "permissions": permissions})


@app.post("/api/permissions/decide")
def decide_permission():
    data = request.get_json(force=True)
    request_id = data.get("request_id")
    allow = bool(data.get("allow"))
    remember = bool(data.get("remember"))
    item, error = consume_permission(request_id, allow, remember)
    if error:
        return jsonify(error), 404
    if not allow:
        return jsonify({"ok": False, "denied": True, "answer": "Permission denied by user."})

    # Grant this capability for exactly one replay when the user did not
    # choose to remember it. This prevents a second confirmation for the
    # same action while keeping future actions gated.
    capability = item["capability"]
    one_time_grants.add(capability)
    try:
        result = command_to_action(item["details"].get("original_command", "")) if item["details"].get("original_command") else None
        if result is None:
            details = item["details"]
            if capability == "browser": result = browser_open(details["url"])
            elif capability == "web_search": result = web_search(details["query"])
            elif capability == "apps": result = launch_app(details["target"])
            elif capability == "files_read": result = read_file(details["path"])
            elif capability == "files_write":
                result = write_file(details["path"], details.get("content", "")) if "content" in details else move_file(details["source"], details["destination"])
            elif capability == "files_delete": result = delete_file(details["path"])
            elif capability == "terminal": result = run_terminal(details["command"])
            elif capability == "screen": result = take_screenshot()
            elif capability == "keyboard": result = keyboard_action(details["action"], details.get("text", ""), details.get("key", ""))
            elif capability == "mouse": result = mouse_action(details["action"], details.get("x"), details.get("y"), details.get("button", "left"))
            elif capability == "voice": result = speak_local(details["text"])
            else: result = {"ok": False, "answer": "Unable to replay permission request."}
    finally:
        one_time_grants.discard(capability)
    return jsonify(result)


@app.post("/api/command")
def command():
    data = request.get_json(force=True)
    cmd = (data.get("command") or "").strip()
    if not cmd:
        return jsonify({"ok": True, "answer": "JARVIS Core online. Type help for commands."})

    # Store the exact command in confirmation details so the decision can replay it.
    result = command_to_action(cmd)
    if result.get("requires_confirmation"):
        pending = pending_permissions.get(result["request_id"])
        if pending:
            pending["details"]["original_command"] = cmd
    return jsonify(result)


@app.post("/api/note")
def create_note():
    data = request.get_json(force=True)
    title = data.get("title", "Untitled")
    body = data.get("body", "")
    folder = {"raw": RAW, "wiki": WIKI, "outputs": OUTPUTS}.get(data.get("folder", "raw"), RAW)
    name = write_note(title, body, folder)
    return jsonify({"ok": True, "name": name})


@app.get("/api/note/<path:name>")
def read_note(name):
    p = (VAULT / name).resolve()
    vault_root = VAULT.resolve()
    if not p.exists() or vault_root not in p.parents:
        return jsonify({"error": "not found"}), 404
    return jsonify({"name": name, "content": p.read_text(encoding="utf-8", errors="ignore")})


@app.get("/api/skills")
def skills():
    result = []
    for p in sorted(SKILLS.glob("*.md")):
        result.append({"name": p.stem, "content": p.read_text(encoding="utf-8", errors="ignore")})
    return jsonify(result)


@app.post("/api/schedule")
def schedule():
    data = request.get_json(force=True)
    title = data.get("title", "Untitled event")
    when = data.get("when", "")
    note = f"Scheduled: {title}\nTime: {when}\nCreated: {dt.datetime.now().isoformat()}"
    write_note("Schedule", note, OUTPUTS)
    return jsonify({"ok": True, "message": f"Queued '{title}' for {when}."})


@app.post("/api/voice/transcribe")
def voice_transcribe():
    result = require_permission(
        "voice",
        "Use the local microphone and local speech-to-text engine.",
        {"action": "transcribe"},
    )
    if result:
        return jsonify(result)
    uploaded = request.files.get("audio")
    if not uploaded:
        return jsonify({"ok": False, "error": "No audio file supplied."}), 400
    temp = BASE / f".voice_{uuid.uuid4().hex}.webm"
    try:
        uploaded.save(temp)
        result = local_transcribe_wav(temp)
        return jsonify(result)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except Exception:
            pass


@app.get("/api/screenshot/<path:name>")
def screenshot_file(name):
    return send_from_directory(SCREENSHOTS, name, as_attachment=False)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050, debug=False)
