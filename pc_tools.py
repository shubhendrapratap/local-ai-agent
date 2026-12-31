"""Permission-gated Windows PC control tools for the local personal AI agent."""

from __future__ import annotations

import datetime
import json
import os
import platform
import re
import shutil
import subprocess
import threading
import webbrowser
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
AUDIT_LOG_PATH = DATA_DIR / "pc_audit.log"

SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

_AUDIT_LOCK = threading.Lock()
_SAFE_IMG_RE = re.compile(r"^[a-zA-Z0-9._-]{3,120}\.png$")

_SHORTCUT_DIRS = {
    "home": lambda: Path.home(),
    "desktop": lambda: Path.home() / "Desktop",
    "documents": lambda: Path.home() / "Documents",
    "downloads": lambda: Path.home() / "Downloads",
    "pictures": lambda: Path.home() / "Pictures",
    "music": lambda: Path.home() / "Music",
    "videos": lambda: Path.home() / "Videos",
    "workspace": lambda: BASE_DIR,
}

_RISKY_CMD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(remove-item|ri|del|erase|rmdir|rd|rm|clear-content|clear-recyclebin)\b", re.I), "Deletes or clears files or folders"),
    (re.compile(r"(\.delete\s*\(|deletefile|deletedirectory|shutil\.rmtree|os\.remove|os\.unlink|\.unlink\s*\()", re.I), "Deletes files or folders programmatically"),
    (re.compile(r"\b(format-volume|diskpart|sdelete|cipher\s+/w)\b|\bformat\s+[a-z]:", re.I), "Formats or wipes a drive"),
    (re.compile(r"\bstop-process|\btaskkill|\bkill\b", re.I), "Stops running processes"),
    (re.compile(r"\b(invoke-expression|\biex\b|encodedcommand|-enc\b)", re.I), "Executes dynamic/encoded code"),
    (re.compile(r"\b(invoke-webrequest|\biwr\b|invoke-restmethod|\birm\b|\bcurl\b|\bwget\b)", re.I), "Makes a network request or downloads content"),
    (re.compile(r"\b(reg\s+(add|delete)|set-itemproperty.*hk(lm|cu)|new-itemproperty.*hk)", re.I), "Modifies Windows Registry"),
    (re.compile(r"\b(restart-computer|stop-computer|shutdown)\b", re.I), "Restarts or shuts down your PC"),
    (re.compile(r"\b(set-executionpolicy|runas|start-process.*-verb\s+runas)\b", re.I), "Changes execution policy or requests admin rights"),
]

_DELETE_CMD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(remove-item|ri|del|erase|rmdir|rd|rm|clear-content|clear-recyclebin)\b", re.I), "Deletes or clears files or folders"),
    (re.compile(r"(\.delete\s*\(|deletefile|deletedirectory|shutil\.rmtree|os\.remove|os\.unlink|\.unlink\s*\()", re.I), "Deletes files or folders programmatically"),
    (re.compile(r"\b(format-volume|diskpart|sdelete|cipher\s+/w)\b|\bformat\s+[a-z]:", re.I), "Formats or wipes a drive"),
    (re.compile(r"\breg\s+delete\b", re.I), "Deletes Windows Registry keys"),
    (re.compile(r"\b(restart-computer|stop-computer|shutdown)\b", re.I), "Restarts or shuts down your PC"),
]


def is_destructive_delete_action(name: str, args: dict[str, Any]) -> tuple[bool, list[str]]:
    """Return (is_destructive, reasons) for actions that delete/wipe files or shut down the PC."""
    if name == "manage_file":
        act = str(args.get("action", "")).strip().lower()
        if act == "delete":
            return True, ["Moves this item to your Windows Recycle Bin (file deletion protection)"]
        return False, []
    if name == "run_command":
        cmd = str(args.get("command", ""))
        reasons = [label for pattern, label in _DELETE_CMD_PATTERNS if pattern.search(cmd)]
        if reasons:
            return True, reasons
    return False, []

_SKIP_SEARCH_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "AppData",
    "$Recycle.Bin",
    "System Volume Information",
}


def resolve_user_path(raw_path: str) -> Path:
    """Resolve user path shortcuts like 'desktop', 'downloads', '~', and env vars."""
    text = (raw_path or "").strip().strip('"').strip("'")
    if not text:
        return BASE_DIR
    low = text.lower()
    if low in _SHORTCUT_DIRS:
        return _SHORTCUT_DIRS[low]().resolve()
    for key, fn in _SHORTCUT_DIRS.items():
        if low.startswith(key + "/") or low.startswith(key + "\\"):
            rest = text[len(key) + 1 :]
            return (fn() / rest).resolve()
    expanded = os.path.expandvars(os.path.expanduser(text))
    p = Path(expanded)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p.resolve()


def _format_size(num: int) -> str:
    n = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{num} B"


def _run_ps(script: str, cwd: Path | None = None, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    timeout = max(3, min(120, int(timeout)))
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        cwd=str(cwd) if cwd and cwd.exists() else str(BASE_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _detect_command_warnings(command: str) -> list[str]:
    warnings = []
    for pattern, label in _RISKY_CMD_PATTERNS:
        if pattern.search(command or ""):
            warnings.append(label)
    return warnings


# ---------- PC Tools ----------

def system_info() -> str:
    """Get basic system information about the user's PC (OS, CPU, RAM, disks, and key folders)."""
    ps = (
        "$os = Get-CimInstance Win32_OperatingSystem; "
        "$cs = Get-CimInstance Win32_ComputerSystem; "
        "$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name; "
        "$disks = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { "
        "  $_.DeviceID + ' ' + [math]::Round($_.FreeSpace/1GB,1) + ' GB free / ' + [math]::Round($_.Size/1GB,1) + ' GB' "
        "}; "
        "Write-Output ('OS: ' + $os.Caption + ' (' + $os.Version + ')'); "
        "Write-Output ('Computer: ' + $env:COMPUTERNAME + ' | User: ' + $env:USERNAME); "
        "Write-Output ('CPU: ' + $cpu); "
        "Write-Output ('RAM: ' + [math]::Round($cs.TotalPhysicalMemory/1GB,1) + ' GB total, ' + [math]::Round($os.FreePhysicalMemory/1MB,1) + ' GB free'); "
        "Write-Output ('Drives: ' + ($disks -join '; '))"
    )
    proc = _run_ps(ps, timeout=15)
    extra = [
        f"Home: {Path.home()}",
        f"Desktop: {Path.home() / 'Desktop'}",
        f"Documents: {Path.home() / 'Documents'}",
        f"Downloads: {Path.home() / 'Downloads'}",
        f"Agent Workspace: {BASE_DIR}",
    ]
    base = proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else (
        f"OS: {platform.platform()}\nMachine: {platform.machine()}\nPython: {platform.python_version()}"
    )
    return base + "\n" + "\n".join(extra)


def list_directory(path: str = "desktop") -> str:
    """List files and folders inside a directory on the user's PC. Shortcuts: desktop, documents, downloads, home, workspace."""
    target = resolve_user_path(path)
    if not target.exists():
        return f"Error: Path does not exist: {target}"
    if not target.is_dir():
        return f"Error: Not a directory: {target}"

    entries = []
    for item in target.iterdir():
        try:
            stat = item.stat()
            kind = "DIR " if item.is_dir() else "FILE"
            size = "-" if item.is_dir() else _format_size(stat.st_size)
            mtime = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            entries.append((not item.is_dir(), item.name.lower(), f"[{kind}] {item.name}  ({size}, {mtime})"))
        except OSError:
            entries.append((True, item.name.lower(), f"[????] {item.name}  (access denied)"))

    entries.sort(key=lambda e: (e[0], e[1]))
    header = f"Directory: {target} ({len(entries)} items)\n"
    if not entries:
        return header + "(empty folder)"
    lines = [e[2] for e in entries[:150]]
    suffix = f"\n... ({len(entries) - 150} more items omitted)" if len(entries) > 150 else ""
    return header + "\n".join(lines) + suffix


def search_files(directory: str = "home", pattern: str = "*") -> str:
    """Search for files matching a name pattern (e.g. '*.pdf' or 'report') under a directory on the user's PC."""
    root = resolve_user_path(directory)
    if not root.exists() or not root.is_dir():
        return f"Error: Directory not found: {root}"
    pat = (pattern or "*").strip().lower()
    use_glob = any(ch in pat for ch in ("*", "?", "["))
    matches: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_SEARCH_DIRS]
        for name in filenames:
            low = name.lower()
            hit = False
            if use_glob:
                hit = Path(low).match(pat)
            else:
                hit = pat in low
            if hit:
                full = Path(dirpath) / name
                try:
                    size = _format_size(full.stat().st_size)
                except OSError:
                    size = "?"
                matches.append(f"- {full} ({size})")
                if len(matches) >= 50:
                    break
        if len(matches) >= 50:
            break

    if not matches:
        return f"No files matching '{pattern}' found under {root}."
    more = " (showing first 50)" if len(matches) == 50 else ""
    return f"Found {len(matches)} file(s){more} under {root}:\n" + "\n".join(matches)


def read_file(path: str, start_line: int = 1, max_lines: int = 200) -> str:
    """Read a text file from the user's PC with line numbers."""
    target = resolve_user_path(path)
    if not target.exists():
        return f"Error: File not found: {target}"
    if not target.is_file():
        return f"Error: Not a file: {target}"

    raw = target.read_bytes()
    if b"\x00" in raw[:4096]:
        return f"Error: '{target.name}' appears to be a binary file ({_format_size(len(raw))})."

    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    start = max(1, int(start_line or 1))
    count = max(1, min(500, int(max_lines or 200)))
    slice_lines = lines[start - 1 : start - 1 + count]
    numbered = [f"{start + i}: {line}" for i, line in enumerate(slice_lines)]
    result = "\n".join(numbered)
    if len(result) > 8000:
        result = result[:8000] + "\n... (truncated at 8000 chars)"
    footer = f"\n\n[Total lines: {len(lines)} | Showing lines {start}-{start + len(slice_lines) - 1}]"
    return f"File: {target}\n\n{result}{footer}"


def write_file(path: str, content: str, overwrite: bool = True) -> str:
    """Create or overwrite a text file on the user's PC."""
    target = resolve_user_path(path)
    if target.exists() and not overwrite:
        return f"Error: File already exists and overwrite=False: {target}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content or "", encoding="utf-8")
    return f"Wrote {len(content or '')} characters to {target}"


def edit_file(path: str, old_text: str, new_text: str) -> str:
    """Replace an exact snippet of text inside an existing file on the user's PC."""
    target = resolve_user_path(path)
    if not target.exists() or not target.is_file():
        return f"Error: File not found: {target}"
    if not old_text:
        return "Error: old_text cannot be empty."
    original = target.read_text(encoding="utf-8", errors="replace")
    occurrences = original.count(old_text)
    if occurrences == 0:
        return f"Error: Could not find exact old_text in {target}."
    updated = original.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    note = f" (replaced 1 of {occurrences} occurrences)" if occurrences > 1 else ""
    return f"Updated {target}{note}."


def manage_file(action: str, source: str, destination: str = "") -> str:
    """Perform a file operation on the user's PC. action must be one of: mkdir, copy, move, delete (sends to Recycle Bin)."""
    act = (action or "").strip().lower()
    src = resolve_user_path(source)

    if act == "mkdir":
        src.mkdir(parents=True, exist_ok=True)
        return f"Created directory: {src}"

    if act == "copy":
        if not src.exists():
            return f"Error: Source not found: {src}"
        if not destination:
            return "Error: destination is required for copy."
        dst = resolve_user_path(destination)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
        return f"Copied {src} -> {dst}"

    if act == "move":
        if not src.exists():
            return f"Error: Source not found: {src}"
        if not destination:
            return "Error: destination is required for move."
        dst = resolve_user_path(destination)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return f"Moved {src} -> {dst}"

    if act == "delete":
        if not src.exists():
            return f"Error: Source not found: {src}"
        # Move to Windows Recycle Bin instead of permanent delete
        escaped = str(src).replace("'", "''")
        if src.is_dir():
            ps = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory('{escaped}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
        else:
            ps = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile('{escaped}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
        proc = _run_ps(ps, timeout=20)
        if proc.returncode != 0:
            return f"Error sending to Recycle Bin: {proc.stderr.strip()}"
        return f"Moved to Recycle Bin: {src}"

    return f"Error: Unknown action '{action}'. Use one of: mkdir, copy, move, delete."


def run_command(command: str, working_dir: str = "", timeout: int = 30) -> str:
    """Run a PowerShell command on the user's Windows PC and return its exit code and output."""
    cmd = (command or "").strip()
    if not cmd:
        return "Error: command cannot be empty."
    cwd = resolve_user_path(working_dir) if working_dir else BASE_DIR
    try:
        proc = _run_ps(cmd, cwd=cwd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"Error: Command timed out after {timeout} seconds."

    parts = [f"Exit code: {proc.returncode}"]
    if proc.stdout.strip():
        parts.append(f"STDOUT:\n{proc.stdout.strip()[:5000]}")
    if proc.stderr.strip():
        parts.append(f"STDERR:\n{proc.stderr.strip()[:2000]}")
    if len(parts) == 1:
        parts.append("(no output)")
    return "\n\n".join(parts)


def open_app_or_url(target: str) -> str:
    """Open a website URL, local file, folder, or Windows application name (e.g. 'notepad', 'calc', 'https://example.com', 'downloads')."""
    raw = (target or "").strip()
    if not raw:
        return "Error: target cannot be empty."
    if raw.lower().startswith(("http://", "https://")):
        webbrowser.open(raw)
        return f"Opened URL in default browser: {raw}"

    if raw.lower() in _SHORTCUT_DIRS:
        p = _SHORTCUT_DIRS[raw.lower()]()
        os.startfile(str(p))
        return f"Opened folder: {p}"

    # Check if it's an existing path first
    candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
    if candidate.exists():
        os.startfile(str(candidate.resolve()))
        return f"Opened: {candidate.resolve()}"

    # Otherwise ask Windows shell to launch the app alias (e.g. notepad, calc, code, explorer)
    if hasattr(os, "startfile"):
        os.startfile(raw)
        return f"Launched: {raw}"
    return "Error: Could not launch target on this OS."


def list_processes(filter_name: str = "") -> str:
    """List running processes on the user's PC sorted by memory usage, optionally filtered by name."""
    filt = (filter_name or "").strip().replace("'", "''")
    if filt:
        ps = (
            f"Get-Process | Where-Object {{ $_.ProcessName -like '*{filt}*' }} | "
            "Sort-Object WorkingSet64 -Descending | Select-Object -First 40 | "
            "ForEach-Object { '{0} (PID {1}) - {2} MB' -f $_.ProcessName, $_.Id, [math]::Round($_.WorkingSet64/1MB,1) }"
        )
    else:
        ps = (
            "Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 30 | "
            "ForEach-Object { '{0} (PID {1}) - {2} MB' -f $_.ProcessName, $_.Id, [math]::Round($_.WorkingSet64/1MB,1) }"
        )
    proc = _run_ps(ps, timeout=15)
    if proc.returncode != 0:
        return f"Error listing processes: {proc.stderr.strip()}"
    out = proc.stdout.strip()
    return out or (f"No processes matching '{filter_name}'." if filter_name else "No processes returned.")


def clipboard_read() -> str:
    """Read the current text contents of the Windows clipboard."""
    proc = _run_ps("Get-Clipboard -Raw", timeout=10)
    if proc.returncode != 0:
        return f"Error reading clipboard: {proc.stderr.strip()}"
    text = proc.stdout
    if not text:
        return "(clipboard is empty or does not contain text)"
    return text[:6000]


def clipboard_write(text: str) -> str:
    """Copy text to the Windows clipboard."""
    content = str(text or "")
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", "$input | Set-Clipboard"],
        input=content,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    if proc.returncode != 0:
        return f"Error writing clipboard: {proc.stderr.strip()}"
    return f"Copied {len(content)} characters to the clipboard."


def take_screenshot(label: str = "screen") -> str:
    """Capture a screenshot of the user's primary screen and save it locally so the user can view it."""
    safe_label = re.sub(r"[^a-zA-Z0-9_-]+", "-", (label or "screen")).strip("-")[:32] or "screen"
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"{ts}-{safe_label}.png"
    out_path = (SCREENSHOTS_DIR / filename).resolve()
    escaped = str(out_path).replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
        "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
        f"$bmp.Save('{escaped}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose(); "
        "Write-Output ($b.Width.ToString() + 'x' + $b.Height.ToString())"
    )
    proc = _run_ps(ps, timeout=20)
    if proc.returncode != 0 or not out_path.exists():
        return f"Error capturing screenshot: {proc.stderr.strip() or 'unknown error'}"
    dims = proc.stdout.strip()
    return f"Screenshot captured ({dims}).\nFilename: {filename}\nSaved to: {out_path}"


# ---------- Metadata & Approval Description ----------

PC_TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "system_info": {
        "func": system_info,
        "label": "System Info",
        "description": "Inspect OS, CPU, RAM, drives, and user folder paths.",
        "risk": "low",
        "default_enabled": True,
    },
    "list_directory": {
        "func": list_directory,
        "label": "List Folder",
        "description": "List files and folders on your PC.",
        "risk": "low",
        "default_enabled": True,
    },
    "search_files": {
        "func": search_files,
        "label": "Search Files",
        "description": "Find files by name or pattern on your PC.",
        "risk": "low",
        "default_enabled": True,
    },
    "read_file": {
        "func": read_file,
        "label": "Read File",
        "description": "Read a text file from your PC.",
        "risk": "low",
        "default_enabled": True,
    },
    "write_file": {
        "func": write_file,
        "label": "Write File",
        "description": "Create or overwrite a text file on your PC.",
        "risk": "medium",
        "default_enabled": True,
    },
    "edit_file": {
        "func": edit_file,
        "label": "Edit File",
        "description": "Modify text inside an existing file on your PC.",
        "risk": "medium",
        "default_enabled": True,
    },
    "manage_file": {
        "func": manage_file,
        "label": "Manage Files",
        "description": "Create folders, copy, move, or recycle files.",
        "risk": "high",
        "default_enabled": True,
    },
    "run_command": {
        "func": run_command,
        "label": "Run PowerShell",
        "description": "Execute a PowerShell command on your Windows PC.",
        "risk": "high",
        "default_enabled": True,
    },
    "open_app_or_url": {
        "func": open_app_or_url,
        "label": "Open App / URL",
        "description": "Launch an app, file, folder, or website on your PC.",
        "risk": "medium",
        "default_enabled": True,
    },
    "list_processes": {
        "func": list_processes,
        "label": "List Processes",
        "description": "View running apps and processes.",
        "risk": "low",
        "default_enabled": True,
    },
    "clipboard_read": {
        "func": clipboard_read,
        "label": "Read Clipboard",
        "description": "Read text currently copied to your clipboard.",
        "risk": "low",
        "default_enabled": True,
    },
    "clipboard_write": {
        "func": clipboard_write,
        "label": "Write Clipboard",
        "description": "Copy text to your Windows clipboard.",
        "risk": "medium",
        "default_enabled": True,
    },
    "take_screenshot": {
        "func": take_screenshot,
        "label": "Take Screenshot",
        "description": "Capture a screenshot of your screen.",
        "risk": "low",
        "default_enabled": True,
    },
}


def describe_pc_action(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Return human-readable approval metadata for a PC tool call."""
    info = PC_TOOL_REGISTRY.get(name, {})
    risk = info.get("risk", "high")
    label = info.get("label", name)
    warnings: list[str] = []
    preview_items: list[dict[str, str]] = []
    summary = f"Run {label}"

    if name == "run_command":
        cmd = str(args.get("command", ""))
        cwd = str(args.get("working_dir", ""))
        resolved_cwd = str(resolve_user_path(cwd)) if cwd else str(BASE_DIR)
        summary = "Run a PowerShell command on your computer"
        warnings = _detect_command_warnings(cmd)
        preview_items.append({"label": "Command", "value": cmd, "mono": "1"})
        preview_items.append({"label": "Working directory", "value": resolved_cwd, "mono": "1"})
    elif name == "read_file":
        p = str(resolve_user_path(str(args.get("path", ""))))
        summary = f"Read file: {Path(p).name}"
        preview_items.append({"label": "Path", "value": p, "mono": "1"})
    elif name == "write_file":
        p = resolve_user_path(str(args.get("path", "")))
        content = str(args.get("content", ""))
        exists = p.exists()
        summary = f"{'Overwrite' if exists else 'Create'} file: {p.name}"
        if exists:
            warnings.append("Overwrites an existing file")
        preview_items.append({"label": "Path", "value": str(p), "mono": "1"})
        preview_items.append({"label": f"Content ({len(content)} chars)", "value": content[:1500], "mono": "1"})
    elif name == "edit_file":
        p = resolve_user_path(str(args.get("path", "")))
        summary = f"Edit file: {p.name}"
        preview_items.append({"label": "Path", "value": str(p), "mono": "1"})
        preview_items.append({"label": "Replace", "value": str(args.get("old_text", ""))[:800], "mono": "1"})
        preview_items.append({"label": "With", "value": str(args.get("new_text", ""))[:800], "mono": "1"})
    elif name == "manage_file":
        act = str(args.get("action", "")).lower()
        src = str(resolve_user_path(str(args.get("source", ""))))
        dst_raw = str(args.get("destination", ""))
        dst = str(resolve_user_path(dst_raw)) if dst_raw else ""
        if act == "delete":
            risk = "high"
            summary = f"Move to Recycle Bin: {Path(src).name}"
            warnings.append("Moves this item to your Windows Recycle Bin")
        elif act == "move":
            risk = "high"
            summary = f"Move / rename: {Path(src).name}"
        elif act == "copy":
            risk = "medium"
            summary = f"Copy: {Path(src).name}"
        elif act == "mkdir":
            risk = "medium"
            summary = f"Create folder: {Path(src).name}"
        preview_items.append({"label": "Action", "value": act})
        preview_items.append({"label": "Source", "value": src, "mono": "1"})
        if dst:
            preview_items.append({"label": "Destination", "value": dst, "mono": "1"})
    elif name == "list_directory":
        p = str(resolve_user_path(str(args.get("path", "desktop"))))
        summary = f"List contents of folder: {p}"
        preview_items.append({"label": "Folder", "value": p, "mono": "1"})
    elif name == "search_files":
        p = str(resolve_user_path(str(args.get("directory", "home"))))
        pat = str(args.get("pattern", "*"))
        summary = f"Search for '{pat}' in {Path(p).name}"
        preview_items.append({"label": "Directory", "value": p, "mono": "1"})
        preview_items.append({"label": "Pattern", "value": pat, "mono": "1"})
    elif name == "open_app_or_url":
        target = str(args.get("target", ""))
        summary = f"Open: {target}"
        preview_items.append({"label": "Target", "value": target, "mono": "1"})
    elif name == "clipboard_write":
        txt = str(args.get("text", ""))
        summary = f"Copy {len(txt)} characters to your clipboard"
        preview_items.append({"label": "Text", "value": txt[:1000]})
    elif name == "clipboard_read":
        summary = "Read the current text from your clipboard"
    elif name == "list_processes":
        filt = str(args.get("filter_name", ""))
        summary = f"List running processes{f' matching {filt}' if filt else ''}"
    elif name == "take_screenshot":
        summary = "Capture a screenshot of your screen"
    elif name == "system_info":
        summary = "Inspect basic system info (OS, CPU, RAM, drives)"

    return {
        "name": name,
        "label": label,
        "risk": risk,
        "summary": summary,
        "warnings": warnings,
        "preview": preview_items,
        "allow_session": risk == "low",
    }


def log_pc_action(name: str, args: dict[str, Any], decision: str, result_preview: str = "", is_error: bool = False) -> None:
    entry = {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "tool": name,
        "decision": decision,
        "arguments": args,
        "error": is_error,
        "result_preview": (result_preview or "")[:400],
    }
    with _AUDIT_LOCK:
        with AUDIT_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def get_audit_log(limit: int = 80) -> list[dict[str, Any]]:
    if not AUDIT_LOG_PATH.exists():
        return []
    with _AUDIT_LOCK:
        lines = AUDIT_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    entries = []
    for line in reversed(lines[-limit:]):
        try:
            entries.append(json.loads(line))
        except Exception:
            continue
    return entries


def get_screenshot_path(filename: str) -> Path | None:
    if not _SAFE_IMG_RE.match(filename or ""):
        return None
    path = (SCREENSHOTS_DIR / filename).resolve()
    if SCREENSHOTS_DIR.resolve() not in path.parents or not path.exists():
        return None
    return path
