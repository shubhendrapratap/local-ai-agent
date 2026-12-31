"""DPI-aware Windows cursor, keyboard, UI Automation, and vision screen tools."""

from __future__ import annotations

import ctypes
import datetime
import json
import math
import re
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

# Enable Per-Monitor DPI awareness so screen pixels and SetCursorPos match 1:1
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

_USER32 = ctypes.windll.user32

# ---------- Win32 SendInput Structs (x64-safe) ----------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


_SendInput = _USER32.SendInput
_SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
_SendInput.restype = wintypes.UINT

_VK_MAP: dict[str, int] = {
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0x12, "menu": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "win": 0x5B, "windows": 0x5B, "super": 0x5B, "lwin": 0x5B, "rwin": 0x5C,
    "enter": 0x0D, "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "spacebar": 0x20,
    "backspace": 0x08, "bs": 0x08,
    "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21,
    "pagedown": 0x22, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "capslock": 0x14, "numlock": 0x90, "printscreen": 0x2C, "prtsc": 0x2C,
    "playpause": 0xB3, "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "nexttrack": 0xB0, "prevtrack": 0xB1,
    "-": 0xBD, "minus": 0xBD, "=": 0xBB, "equal": 0xBB, "plus": 0xBB,
    "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE,
    ",": 0xBC, ".": 0xBE, "/": 0xBF, "`": 0xC0,
}
for _i in range(1, 13):
    _VK_MAP[f"f{_i}"] = 0x6F + _i
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    _VK_MAP[_d] = ord(_d)

_EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E, 0x5B, 0x5C, 0xA3, 0xA5, 0x2C,
}

_DPI_PS_HEADER = (
    "Add-Type -AssemblyName System.Windows.Forms,System.Drawing,UIAutomationClient,UIAutomationTypes\n"
    "if (-not ('Win32.DpiHelper' -as [type])) {\n"
    "  Add-Type -Namespace Win32 -Name DpiHelper -MemberDefinition "
    "'[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware(); "
    "[DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr hWnd); "
    "[DllImport(\"user32.dll\")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow); "
    "[DllImport(\"user32.dll\")] public static extern IntPtr GetForegroundWindow();'\n"
    "}\n"
    "[Win32.DpiHelper]::SetProcessDPIAware() | Out-Null\n"
)


def _run_ps(script: str, timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _screen_bounds() -> tuple[int, int, int, int]:
    """Return virtual screen bounds (left, top, width, height) in DPI-aware pixels."""
    left = int(_USER32.GetSystemMetrics(76))   # SM_XVIRTUALSCREEN
    top = int(_USER32.GetSystemMetrics(77))    # SM_YVIRTUALSCREEN
    width = int(_USER32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    height = int(_USER32.GetSystemMetrics(79)) # SM_CYVIRTUALSCREEN
    if width <= 0 or height <= 0:
        width = int(_USER32.GetSystemMetrics(0))
        height = int(_USER32.GetSystemMetrics(1))
        left, top = 0, 0
    return left, top, width, height


def _cursor_pos() -> tuple[int, int]:
    pt = (wintypes.LONG * 2)()
    _USER32.GetCursorPos(pt)
    return int(pt[0]), int(pt[1])


def _is_failsafe_triggered() -> bool:
    x, y = _cursor_pos()
    return x <= 2 and y <= 2


def _clamp_to_screen(x: int, y: int) -> tuple[int, int]:
    left, top, width, height = _screen_bounds()
    cx = max(left, min(left + width - 1, int(x)))
    cy = max(top, min(top + height - 1, int(y)))
    return cx, cy


def _send_inputs(items: list[INPUT]) -> None:
    arr = (INPUT * len(items))(*items)
    _SendInput(len(items), arr, ctypes.sizeof(INPUT))


def _mouse_event(flags: int, data: int = 0) -> None:
    inp = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, data, flags, 0, 0))
    _send_inputs([inp])


def _smooth_move_to(target_x: int, target_y: int, smooth: bool = True, duration: float = 0.28) -> bool:
    """Move cursor smoothly to (target_x, target_y). Returns False if fail-safe corner triggered."""
    tx, ty = _clamp_to_screen(target_x, target_y)
    if _is_failsafe_triggered():
        return False
    if not smooth:
        _USER32.SetCursorPos(tx, ty)
        return True
    sx, sy = _cursor_pos()
    dist = math.hypot(tx - sx, ty - sy)
    if dist < 4:
        _USER32.SetCursorPos(tx, ty)
        return True
    steps = max(8, min(28, int(dist / 35)))
    step_sleep = duration / steps
    for i in range(1, steps + 1):
        if _is_failsafe_triggered():
            return False
        t = i / steps
        # Smooth ease-in-out cubic
        e = t * t * (3 - 2 * t)
        nx = int(round(sx + (tx - sx) * e))
        ny = int(round(sy + (ty - sy) * e))
        _USER32.SetCursorPos(nx, ny)
        time.sleep(step_sleep)
    _USER32.SetCursorPos(tx, ty)
    return True


def _click_buttons(button: str, clicks: int) -> None:
    btn = (button or "left").strip().lower()
    if btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    elif btn == "middle":
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    else:
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
    count = max(1, min(3, int(clicks or 1)))
    for i in range(count):
        _mouse_event(down)
        time.sleep(0.03)
        _mouse_event(up)
        if i < count - 1:
            time.sleep(0.06)


def _send_unicode_char(ch: str) -> None:
    # Handle BMP & surrogate pairs cleanly via UTF-16LE
    encoded = ch.encode("utf-16-le")
    for idx in range(0, len(encoded), 2):
        code_unit = int.from_bytes(encoded[idx : idx + 2], "little")
        down = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, code_unit, KEYEVENTF_UNICODE, 0, 0))
        up = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, code_unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))
        _send_inputs([down, up])


def _send_vk(vk: int, is_up: bool = False) -> None:
    flags = KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0
    if is_up:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, 0, flags, 0, 0))
    _send_inputs([inp])


def _capture_preview_crosshair(x: int, y: int, label: str = "target", rect: dict[str, int] | None = None) -> str | None:
    """Capture a zoomed PNG crop centered on (x, y) with a red target crosshair (and optional element box)."""
    tx, ty = _clamp_to_screen(x, y)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:19]
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "-", label or "target").strip("-")[:20] or "target"
    filename = f"preview-{ts}-{safe}.png"
    out_path = (SCREENSHOTS_DIR / filename).resolve()
    escaped = str(out_path).replace("'", "''")

    box_draw = ""
    if rect:
        bx = int(rect.get("x", tx))
        by = int(rect.get("y", ty))
        bw = max(4, int(rect.get("w", 20)))
        bh = max(4, int(rect.get("h", 20)))
        box_draw = (
            "$bpen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(220, 56, 189, 248), 2)\n"
            f"$g.DrawRectangle($bpen, {bx} - $sx, {by} - $sy, {bw}, {bh})\n"
            "$bpen.Dispose()\n"
        )

    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing\n"
        "if (-not ('Win32.DpiPrev' -as [type])) {\n"
        "  Add-Type -Namespace Win32 -Name DpiPrev -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();'\n"
        "}\n"
        "[Win32.DpiPrev]::SetProcessDPIAware() | Out-Null\n"
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen\n"
        "$w = 520; $h = 300\n"
        f"$sx = [Math]::Max($b.Left, [Math]::Min($b.Right - $w, {tx} - [int]($w/2)))\n"
        f"$sy = [Math]::Max($b.Top, [Math]::Min($b.Bottom - $h, {ty} - [int]($h/2)))\n"
        "$bmp = New-Object System.Drawing.Bitmap($w, $h)\n"
        "$g = [System.Drawing.Graphics]::FromImage($bmp)\n"
        "$g.CopyFromScreen($sx, $sy, 0, 0, $bmp.Size)\n"
        f"{box_draw}"
        "$pen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(245, 239, 68, 68), 3)\n"
        f"$cx = {tx} - $sx; $cy = {ty} - $sy\n"
        "$g.DrawEllipse($pen, $cx - 14, $cy - 14, 28, 28)\n"
        "$g.DrawLine($pen, $cx - 24, $cy, $cx - 5, $cy)\n"
        "$g.DrawLine($pen, $cx + 5, $cy, $cx + 24, $cy)\n"
        "$g.DrawLine($pen, $cx, $cy - 24, $cx, $cy - 5)\n"
        "$g.DrawLine($pen, $cx, $cy + 5, $cx, $cy + 24)\n"
        f"$bmp.Save('{escaped}', [System.Drawing.Imaging.ImageFormat]::Png)\n"
        "$pen.Dispose(); $g.Dispose(); $bmp.Dispose()\n"
        "Write-Output 'OK'\n"
    )
    try:
        proc = _run_ps(ps, timeout=12)
        if proc.returncode == 0 and out_path.exists():
            return filename
    except Exception:
        pass
    return None


def _ps_quote(value: str) -> str:
    return "'" + str(value or "").replace("'", "''") + "'"


def _query_ui_elements(window_title: str = "", query: str = "", control_type: str = "", max_items: int = 60) -> list[dict[str, Any]]:
    """Use Windows UI Automation to find visible interactive elements with exact DPI-aware bounds."""
    wt = _ps_quote(window_title.strip())
    q = _ps_quote(query.strip())
    ct = _ps_quote(control_type.strip().lower())
    cap = max(1, min(120, int(max_items or 60)))

    ps = _DPI_PS_HEADER + f"""
$ErrorActionPreference = 'SilentlyContinue'
$wt = {wt}
$q = {q}
$ctFilter = {ct}
$cap = {cap}

$root = [System.Windows.Automation.AutomationElement]::RootElement
$targetWin = $null

if ($wt -ne '') {{
    $winCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Window
    )
    $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $winCond)
    foreach ($w in $wins) {{
        if ($w.Current.Name -and $w.Current.Name.ToLower().Contains($wt.ToLower())) {{
            $targetWin = $w
            break
        }}
    }}
}} else {{
    $fg = [Win32.DpiHelper]::GetForegroundWindow()
    if ($fg -ne [IntPtr]::Zero) {{
        $targetWin = [System.Windows.Automation.AutomationElement]::FromHandle($fg)
    }}
}}

if ($null -eq $targetWin) {{
    Write-Output '[]'
    exit 0
}}

$interactive = @('Button','Hyperlink','Edit','ComboBox','CheckBox','RadioButton','TabItem','MenuItem','ListItem','TreeItem','SplitButton','Text','Document')
$all = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$results = New-Object System.Collections.Generic.List[object]

foreach ($el in $all) {{
    if ($results.Count -ge $cap) {{ break }}
    $cur = $el.Current
    if ($cur.IsOffscreen -or -not $cur.IsEnabled) {{ continue }}
    $rect = $cur.BoundingRectangle
    if ($rect.Width -lt 4 -or $rect.Height -lt 4 -or [double]::IsInfinity($rect.X) -or [double]::IsInfinity($rect.Y)) {{ continue }}

    $ctype = $cur.ControlType.ProgrammaticName -replace '^ControlType\\.', ''
    if ($interactive -notcontains $ctype) {{ continue }}
    if ($ctFilter -ne '' -and $ctype.ToLower() -ne $ctFilter) {{ continue }}

    $name = ($cur.Name -replace '\\s+', ' ').Trim()
    if ($name -eq '' -and $ctype -eq 'Text') {{ continue }}
    if ($name -eq '' -and $q -ne '') {{ continue }}
    if ($q -ne '' -and -not $name.ToLower().Contains($q.ToLower())) {{ continue }}
    if ($name -eq '' -and $ctype -notin @('Edit','ComboBox')) {{ continue }}

    $cx = [int][Math]::Round($rect.X + $rect.Width / 2)
    $cy = [int][Math]::Round($rect.Y + $rect.Height / 2)
    $results.Add([PSCustomObject]@{{
        window = $targetWin.Current.Name
        name = if ($name.Length -gt 90) {{ $name.Substring(0, 90) }} else {{ $name }}
        type = $ctype
        cx = $cx
        cy = $cy
        x = [int][Math]::Round($rect.X)
        y = [int][Math]::Round($rect.Y)
        w = [int][Math]::Round($rect.Width)
        h = [int][Math]::Round($rect.Height)
    }})
}}

if ($results.Count -eq 0) {{
    Write-Output '[]'
}} else {{
    $results | ConvertTo-Json -Depth 3 -Compress
}}
"""
    proc = _run_ps(ps, timeout=25)
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    raw = proc.stdout.strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list):
            return parsed
    except Exception:
        pass
    return []


# Cache resolved UI elements briefly so approval preview & execution click the exact same target
_LAST_ELEMENT_CACHE: dict[str, dict[str, Any]] = {}


def _element_cache_key(name: str, control_type: str, window_title: str) -> str:
    return f"{window_title.strip().lower()}|{control_type.strip().lower()}|{name.strip().lower()}"


def _resolve_best_ui_element(name: str, control_type: str = "", window_title: str = "") -> dict[str, Any] | None:
    elements = _query_ui_elements(window_title=window_title, query=name, control_type=control_type, max_items=30)
    if not elements:
        return None
    target_low = name.strip().lower()
    # Prefer exact match, then starts-with, then clickable control types
    def score(item: dict[str, Any]) -> tuple[int, int, int]:
        n = str(item.get("name", "")).strip().lower()
        exact = 0 if n == target_low else (1 if n.startswith(target_low) else 2)
        clickable = 0 if item.get("type") in ("Button", "Hyperlink", "MenuItem", "TabItem", "Edit", "CheckBox", "RadioButton", "ListItem") else 1
        return (exact, clickable, len(n))

    elements.sort(key=score)
    return elements[0]


# ---------- Public Agent Tools ----------

def list_windows() -> str:
    """List open visible desktop windows with their titles, positions, and sizes."""
    ps = _DPI_PS_HEADER + """
$root = [System.Windows.Automation.AutomationElement]::RootElement
$winCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Window
)
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $winCond)
$fg = [Win32.DpiHelper]::GetForegroundWindow()
$lines = New-Object System.Collections.Generic.List[string]
foreach ($w in $wins) {
    $c = $w.Current
    if (-not $c.Name -or $c.IsOffscreen) { continue }
    $r = $c.BoundingRectangle
    if ($r.Width -lt 80 -or $r.Height -lt 40 -or [double]::IsInfinity($r.X)) { continue }
    $active = if ($c.NativeWindowHandle -eq $fg.ToInt64()) { ' [ACTIVE]' } else { '' }
    $lines.Add(('- ' + $c.Name + $active + '  (' + [int]$r.X + ',' + [int]$r.Y + ' ' + [int]$r.Width + 'x' + [int]$r.Height + ')'))
}
if ($lines.Count -eq 0) { Write-Output 'No visible windows found.' } else { $lines -join "`n" }
"""
    proc = _run_ps(ps, timeout=15)
    if proc.returncode != 0:
        return f"Error listing windows: {proc.stderr.strip()}"
    return proc.stdout.strip() or "No visible windows found."


def focus_window(title_query: str) -> str:
    """Bring an open desktop window matching title_query to the foreground."""
    q = _ps_quote((title_query or "").strip())
    if not (title_query or "").strip():
        return "Error: title_query cannot be empty."
    ps = _DPI_PS_HEADER + f"""
$q = {q}.ToLower()
$root = [System.Windows.Automation.AutomationElement]::RootElement
$winCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Window
)
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $winCond)
foreach ($w in $wins) {{
    $c = $w.Current
    if ($c.Name -and $c.Name.ToLower().Contains($q)) {{
        $hwnd = [IntPtr]$c.NativeWindowHandle
        [Win32.DpiHelper]::ShowWindow($hwnd, 9) | Out-Null
        [Win32.DpiHelper]::SetForegroundWindow($hwnd) | Out-Null
        Write-Output ('Focused: ' + $c.Name)
        exit 0
    }}
}}
Write-Output 'NOT_FOUND'
"""
    proc = _run_ps(ps, timeout=15)
    out = proc.stdout.strip()
    if out == "NOT_FOUND" or not out:
        return f"No open window found matching '{title_query}'."
    return out


def inspect_screen_elements(window_title: str = "", query: str = "", max_items: int = 50) -> str:
    """List clickable UI elements (buttons, links, inputs, tabs, menus) in the active or named window with exact pixel center coordinates (cx, cy)."""
    items = _query_ui_elements(window_title=window_title, query=query, max_items=max_items)
    if not items:
        scope = f"window matching '{window_title}'" if window_title else "active window"
        extra = f" matching '{query}'" if query else ""
        return f"No interactive UI elements{extra} found in {scope}. Try look_at_screen(draw_grid=True) to locate visual targets instead."
    win_name = items[0].get("window", "Window")
    lines = [f"Window: {win_name} ({len(items)} element(s)):"]
    for el in items:
        nm = el.get("name") or "(unnamed)"
        lines.append(f"- [{el['type']}] \"{nm}\" -> center=({el['cx']}, {el['cy']}) size={el['w']}x{el['h']}")
    return "\n".join(lines)


def look_at_screen(label: str = "screen", draw_grid: bool = True) -> str:
    """Capture the screen and attach it visually so you can see what is currently on the user's desktop. When draw_grid=True, pixel coordinate lines are drawn to help aim click_at accurately."""
    safe_label = re.sub(r"[^a-zA-Z0-9_-]+", "-", (label or "screen")).strip("-")[:28] or "screen"
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"{ts}-{safe_label}.png"
    out_path = (SCREENSHOTS_DIR / filename).resolve()
    escaped = str(out_path).replace("'", "''")
    grid_block = ""
    if draw_grid:
        grid_block = """
$gpen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(95, 255, 80, 80), 1)
$font = New-Object System.Drawing.Font('Consolas', 11, [System.Drawing.FontStyle]::Bold)
$bgBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(180, 0, 0, 0))
$txtBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 255, 220, 120))
for ($gx = 200; $gx -lt $b.Width; $gx += 200) {
    $g.DrawLine($gpen, $gx, 0, $gx, $b.Height)
    $label = [string]($b.Left + $gx)
    $g.FillRectangle($bgBrush, $gx + 3, 4, 46, 18)
    $g.DrawString($label, $font, $txtBrush, $gx + 4, 4)
}
for ($gy = 200; $gy -lt $b.Height; $gy += 200) {
    $g.DrawLine($gpen, 0, $gy, $b.Width, $gy)
    $label = [string]($b.Top + $gy)
    $g.FillRectangle($bgBrush, 4, $gy + 3, 46, 18)
    $g.DrawString($label, $font, $txtBrush, 5, $gy + 3)
}
$gpen.Dispose(); $font.Dispose(); $bgBrush.Dispose(); $txtBrush.Dispose()
"""
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing\n"
        "if (-not ('Win32.DpiShot' -as [type])) {\n"
        "  Add-Type -Namespace Win32 -Name DpiShot -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();'\n"
        "}\n"
        "[Win32.DpiShot]::SetProcessDPIAware() | Out-Null\n"
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen\n"
        "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height)\n"
        "$g = [System.Drawing.Graphics]::FromImage($bmp)\n"
        "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)\n"
        f"{grid_block}"
        f"$bmp.Save('{escaped}', [System.Drawing.Imaging.ImageFormat]::Png)\n"
        "$g.Dispose(); $bmp.Dispose()\n"
        "Write-Output ($b.Width.ToString() + 'x' + $b.Height.ToString() + ' origin=' + $b.Left + ',' + $b.Top)\n"
    )
    proc = _run_ps(ps, timeout=20)
    if proc.returncode != 0 or not out_path.exists():
        return f"Error capturing screen: {proc.stderr.strip() or 'unknown error'}"
    info = proc.stdout.strip()
    cx, cy = _cursor_pos()
    return (
        f"Screen captured ({info}, cursor at {cx},{cy}, grid={'on' if draw_grid else 'off'}).\n"
        f"Filename: {filename}\n"
        f"Saved to: {out_path}"
    )


def get_cursor_position() -> str:
    """Get the current mouse cursor (x, y) coordinates and screen resolution."""
    x, y = _cursor_pos()
    left, top, width, height = _screen_bounds()
    return f"Cursor: ({x}, {y}) | Screen: {width}x{height} (origin {left},{top})"


def move_cursor(x: int, y: int, smooth: bool = True) -> str:
    """Move the mouse cursor to screen pixel coordinates (x, y)."""
    tx, ty = _clamp_to_screen(x, y)
    ok = _smooth_move_to(tx, ty, smooth=bool(smooth))
    if not ok:
        return "Aborted: fail-safe top-left corner (0,0) triggered by user."
    return f"Moved cursor to ({tx}, {ty})."


def click_at(x: int, y: int, button: str = "left", clicks: int = 1, target_label: str = "") -> str:
    """Move the cursor to exact screen coordinates (x, y) and click. button: left, right, or middle."""
    time.sleep(0.25)  # Give UI approval click a moment to settle
    tx, ty = _clamp_to_screen(x, y)
    ok = _smooth_move_to(tx, ty, smooth=True)
    if not ok:
        return "Aborted: fail-safe top-left corner (0,0) triggered by user."
    time.sleep(0.05)
    _click_buttons(button, clicks)
    desc = f" ({target_label})" if target_label else ""
    return f"Clicked {button} x{max(1, min(3, int(clicks or 1)))} at ({tx}, {ty}){desc}."


def click_ui_element(name: str, control_type: str = "", window_title: str = "", button: str = "left", clicks: int = 1) -> str:
    """Find a visible button, link, input, tab, or menu item by name using Windows UI Automation, move the cursor to its exact center, and click it."""
    time.sleep(0.25)
    key = _element_cache_key(name, control_type, window_title)
    cached = _LAST_ELEMENT_CACHE.pop(key, None)
    if cached and (time.time() - cached.get("_ts", 0)) < 310:
        el = cached
    else:
        el = _resolve_best_ui_element(name, control_type=control_type, window_title=window_title)
    if not el:
        return (
            f"Error: Could not find UI element matching '{name}'"
            f"{f' ({control_type})' if control_type else ''}"
            f"{f' in {window_title}' if window_title else ''}. "
            "Try inspect_screen_elements or look_at_screen first."
        )
    cx, cy = int(el["cx"]), int(el["cy"])
    ok = _smooth_move_to(cx, cy, smooth=True)
    if not ok:
        return "Aborted: fail-safe top-left corner (0,0) triggered by user."
    time.sleep(0.05)
    _click_buttons(button, clicks)
    return f"Clicked [{el['type']}] \"{el.get('name', name)}\" ({button} x{max(1, min(3, int(clicks or 1)))}) at ({cx}, {cy})."


def drag_cursor(start_x: int, start_y: int, end_x: int, end_y: int, button: str = "left") -> str:
    """Click and drag from (start_x, start_y) to (end_x, end_y)."""
    time.sleep(0.25)
    sx, sy = _clamp_to_screen(start_x, start_y)
    ex, ey = _clamp_to_screen(end_x, end_y)
    if not _smooth_move_to(sx, sy, smooth=True):
        return "Aborted: fail-safe top-left corner (0,0) triggered by user."
    btn = (button or "left").strip().lower()
    down = MOUSEEVENTF_RIGHTDOWN if btn == "right" else MOUSEEVENTF_LEFTDOWN
    up = MOUSEEVENTF_RIGHTUP if btn == "right" else MOUSEEVENTF_LEFTUP
    _mouse_event(down)
    time.sleep(0.08)
    ok = _smooth_move_to(ex, ey, smooth=True, duration=0.45)
    time.sleep(0.06)
    _mouse_event(up)
    if not ok:
        return f"Drag aborted partway by fail-safe corner (released mouse button)."
    return f"Dragged ({sx}, {sy}) -> ({ex}, {ey}) with {btn} button."


def scroll_at(amount: int = -5, x: int = -1, y: int = -1) -> str:
    """Scroll vertically at (x, y) or the current cursor position. Positive scrolls UP, negative scrolls DOWN."""
    if x >= 0 and y >= 0:
        if not _smooth_move_to(x, y, smooth=True, duration=0.18):
            return "Aborted: fail-safe top-left corner (0,0) triggered by user."
    steps = max(-30, min(30, int(amount or 0)))
    if steps == 0:
        return "No scroll performed (amount=0)."
    delta = steps * WHEEL_DELTA
    _mouse_event(MOUSEEVENTF_WHEEL, data=delta & 0xFFFFFFFF)
    cx, cy = _cursor_pos()
    direction = "up" if steps > 0 else "down"
    return f"Scrolled {direction} by {abs(steps)} notch(es) at ({cx}, {cy})."


def type_text(text: str, press_enter: bool = False, delay_ms: int = 8) -> str:
    """Type Unicode text into the currently focused window or input field using Win32 SendInput."""
    content = str(text or "")
    if not content:
        return "Error: text cannot be empty."
    if len(content) > 2000:
        return "Error: text exceeds 2000 character safety limit."
    time.sleep(0.25)
    delay_s = max(0, min(100, int(delay_ms or 8))) / 1000.0
    for ch in content:
        if _is_failsafe_triggered():
            return "Aborted typing: fail-safe top-left corner (0,0) triggered by user."
        if ch == "\r":
            continue
        if ch == "\n":
            _send_vk(0x0D, False)
            time.sleep(0.01)
            _send_vk(0x0D, True)
        else:
            _send_unicode_char(ch)
        if delay_s:
            time.sleep(delay_s)
    if press_enter:
        time.sleep(0.04)
        _send_vk(0x0D, False)
        time.sleep(0.02)
        _send_vk(0x0D, True)
    return f"Typed {len(content)} character(s){' and pressed Enter' if press_enter else ''}."


def press_hotkey(keys: str) -> str:
    """Press a key or keyboard shortcut combination, e.g. 'ctrl+c', 'alt+tab', 'win+r', 'enter', 'esc', 'ctrl+shift+esc'."""
    raw = (keys or "").strip().lower()
    if not raw:
        return "Error: keys cannot be empty."
    parts = [p.strip() for p in re.split(r"[+,\s]+", raw) if p.strip()]
    vks: list[int] = []
    for p in parts:
        vk = _VK_MAP.get(p)
        if vk is None:
            return f"Error: Unknown key name '{p}'."
        vks.append(vk)

    time.sleep(0.25)
    for vk in vks:
        _send_vk(vk, False)
        time.sleep(0.025)
    for vk in reversed(vks):
        _send_vk(vk, True)
        time.sleep(0.02)
    return f"Pressed hotkey: {'+'.join(parts)}."


# ---------- Registry & Approval Previews ----------

GUI_TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "list_windows": {
        "func": list_windows,
        "label": "List Windows",
        "description": "See open desktop windows, titles, and bounds.",
        "risk": "low",
        "default_enabled": True,
    },
    "focus_window": {
        "func": focus_window,
        "label": "Focus Window",
        "description": "Bring a matching open window to the front.",
        "risk": "medium",
        "default_enabled": True,
    },
    "inspect_screen_elements": {
        "func": inspect_screen_elements,
        "label": "Inspect UI Elements",
        "description": "Read exact buttons, inputs, tabs & coordinates via Windows UI Automation.",
        "risk": "low",
        "default_enabled": True,
    },
    "look_at_screen": {
        "func": look_at_screen,
        "label": "Look at Screen (Vision)",
        "description": "Capture screen with optional coordinate grid so the AI can see targets.",
        "risk": "low",
        "default_enabled": True,
    },
    "get_cursor_position": {
        "func": get_cursor_position,
        "label": "Get Cursor Position",
        "description": "Check current mouse coordinates and screen size.",
        "risk": "low",
        "default_enabled": True,
    },
    "move_cursor": {
        "func": move_cursor,
        "label": "Move Cursor",
        "description": "Move the mouse cursor smoothly to (x, y).",
        "risk": "medium",
        "default_enabled": True,
    },
    "click_ui_element": {
        "func": click_ui_element,
        "label": "Click UI Element",
        "description": "Find a button/link/input by name and click it accurately.",
        "risk": "high",
        "default_enabled": True,
    },
    "click_at": {
        "func": click_at,
        "label": "Click Coordinates",
        "description": "Move cursor to (x, y) and click with visual target preview.",
        "risk": "high",
        "default_enabled": True,
    },
    "drag_cursor": {
        "func": drag_cursor,
        "label": "Drag Cursor",
        "description": "Click and drag from one point to another on screen.",
        "risk": "high",
        "default_enabled": True,
    },
    "scroll_at": {
        "func": scroll_at,
        "label": "Scroll Mouse Wheel",
        "description": "Scroll up or down at a position on screen.",
        "risk": "medium",
        "default_enabled": True,
    },
    "type_text": {
        "func": type_text,
        "label": "Type Text",
        "description": "Type text into the currently focused field using SendInput.",
        "risk": "high",
        "default_enabled": True,
    },
    "press_hotkey": {
        "func": press_hotkey,
        "label": "Press Key / Hotkey",
        "description": "Send keyboard keys or shortcuts (e.g. ctrl+c, alt+tab, enter).",
        "risk": "high",
        "default_enabled": True,
    },
}


def describe_gui_action(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Return human-readable approval metadata (including red-crosshair target preview crop for clicks)."""
    info = GUI_TOOL_REGISTRY.get(name, {})
    risk = info.get("risk", "high")
    label = info.get("label", name)
    warnings: list[str] = []
    preview_items: list[dict[str, str]] = []
    preview_image: str | None = None
    summary = f"Run {label}"

    if name == "click_at":
        x = int(args.get("x", 0))
        y = int(args.get("y", 0))
        btn = str(args.get("button", "left"))
        clicks = int(args.get("clicks", 1) or 1)
        tgt = str(args.get("target_label", ""))
        summary = f"{btn.title()} click{f' x{clicks}' if clicks > 1 else ''} at ({x}, {y}){f' — {tgt}' if tgt else ''}"
        preview_image = _capture_preview_crosshair(x, y, tgt or "click")
        preview_items.append({"label": "Target coordinates", "value": f"({x}, {y}) · {btn} x{clicks}", "mono": "1"})
    elif name == "click_ui_element":
        elem_name = str(args.get("name", ""))
        ctype = str(args.get("control_type", ""))
        wtitle = str(args.get("window_title", ""))
        btn = str(args.get("button", "left"))
        clicks = int(args.get("clicks", 1) or 1)
        el = _resolve_best_ui_element(elem_name, control_type=ctype, window_title=wtitle)
        if el:
            el["_ts"] = time.time()
            _LAST_ELEMENT_CACHE[_element_cache_key(elem_name, ctype, wtitle)] = el
            cx, cy = int(el["cx"]), int(el["cy"])
            summary = f"{btn.title()} click [{el['type']}] \"{el.get('name', elem_name)}\" at ({cx}, {cy})"
            preview_image = _capture_preview_crosshair(cx, cy, elem_name, rect=el)
            preview_items.append({"label": "Matched element", "value": f"[{el['type']}] \"{el.get('name', '')}\" in {el.get('window', '')}"})
            preview_items.append({"label": "Exact center", "value": f"({cx}, {cy})", "mono": "1"})
        else:
            summary = f"Click UI element matching \"{elem_name}\" (not currently found)"
            warnings.append("Element wasn't found yet — clicking Allow will re-check once and report if missing.")
            preview_items.append({"label": "Query", "value": elem_name})
    elif name == "move_cursor":
        x, y = int(args.get("x", 0)), int(args.get("y", 0))
        summary = f"Move mouse cursor to ({x}, {y})"
        preview_image = _capture_preview_crosshair(x, y, "move")
    elif name == "drag_cursor":
        sx, sy = int(args.get("start_x", 0)), int(args.get("start_y", 0))
        ex, ey = int(args.get("end_x", 0)), int(args.get("end_y", 0))
        summary = f"Drag mouse from ({sx}, {sy}) to ({ex}, {ey})"
        preview_image = _capture_preview_crosshair(ex, ey, "drag-end")
    elif name == "scroll_at":
        amt = int(args.get("amount", -5))
        summary = f"Scroll {'up' if amt > 0 else 'down'} by {abs(amt)} notch(es)"
    elif name == "type_text":
        txt = str(args.get("text", ""))
        pe = bool(args.get("press_enter", False))
        summary = f"Type {len(txt)} character(s){' and press Enter' if pe else ''}"
        if pe:
            warnings.append("Will press Enter right after typing")
        preview_items.append({"label": "Text to type", "value": txt[:1200], "mono": "1"})
    elif name == "press_hotkey":
        keys = str(args.get("keys", ""))
        summary = f"Press keyboard shortcut: {keys}"
        if any(k in keys.lower() for k in ("alt+f4", "ctrl+w", "delete", "del", "enter", "win+r")):
            warnings.append("May close windows, submit forms, delete items, or open Run dialog")
        preview_items.append({"label": "Keys", "value": keys, "mono": "1"})
    elif name == "focus_window":
        summary = f"Bring window matching '{args.get('title_query', '')}' to the front"
    elif name == "inspect_screen_elements":
        wt = str(args.get("window_title", ""))
        q = str(args.get("query", ""))
        summary = f"Inspect UI elements in {wt or 'active window'}{f' matching \"{q}\"' if q else ''}"
    elif name == "look_at_screen":
        summary = "Capture screen with coordinate grid so the AI can see it"
    elif name == "list_windows":
        summary = "List open desktop windows"
    elif name == "get_cursor_position":
        summary = "Check current mouse position"

    return {
        "name": name,
        "label": label,
        "risk": risk,
        "summary": summary,
        "warnings": warnings,
        "preview": preview_items,
        "preview_image": f"/api/screenshots/{preview_image}" if preview_image else None,
        "allow_session": risk == "low",
    }
