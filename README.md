# Local Personal AI Agent

A private, local-first personal AI agent powered by **Ollama** (tested with `gemma4:12b`) with a sleek offline web interface, Windows PC control, vision + cursor/keyboard automation, and PIN-protected mobile access (Wi-Fi or Tailscale).

## Features
- **Local Web UI** (`server.py` + `static/`) — Zero external CDN calls, dark/light theme, streaming responses, thinking accordion, Markdown rendering, saved conversations, notes drawer, and PC activity log.
- **Permission & Delete Protection** — Defaults to `Auto (no deletes)`: runs normal tasks directly while **always asking permission** before deleting/wiping files or running destructive commands. Saying *"ask my permission"* / *"confirm first"* in chat enforces full approval cards for that turn. Switch anytime between `Auto (no deletes)`, `Auto reads`, and `Ask all PC`.
- **Windows PC Control** (`pc_tools.py`) — System info, directory listing, file search/read/write/edit, copy/move/mkdir, Recycle Bin delete, PowerShell execution, process list, clipboard read/write, app/URL launcher, and screenshots.
- **Vision, Cursor & Keyboard Automation** (`gui_tools.py`) — DPI-aware Windows UI Automation element inspection + clicking, vision screenshot grid fallback (`gemma4:12b`), smooth cursor movement, drag/scroll, native Win32 `SendInput` Unicode typing and hotkeys, red-crosshair click preview cards, and a top-left corner `(0, 0)` emergency fail-safe.
- **Web & Personal Tools** (`agent_tools.py`) — DuckDuckGo web search, readable web page fetcher, safe AST calculator, local date/time, and markdown notes.
- **Mobile & Remote Access** — Run with `--lan` (or `start_mobile.bat`) for PIN-protected access from your phone on Wi-Fi or anywhere via **Tailscale**.

## Requirements
- Windows 10/11
- Python 3.10+
- [Ollama](https://ollama.com/) with a tool/vision-capable model (e.g. `ollama pull gemma4:12b`)

## Quick Start
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

- **PC only:** Double-click `start_agent.bat` (or run `.\.venv\Scripts\python.exe server.py --open`) → http://127.0.0.1:8765
- **PC + Mobile / Tailscale (PIN-protected):** Double-click `start_mobile.bat` (or run `.\.venv\Scripts\python.exe server.py --lan --open`)

On first mobile launch, a random 8-digit PIN is generated in `data/mobile_pin.txt` (gitignored). Use `--new-pin` to rotate it.

## Optional Custom Ollama Model
```powershell
ollama create gemma-agent -f Modelfile
```

## Security Notes
- `data/` (chats, notes, screenshots, audit log, and `mobile_pin.txt`) is excluded by `.gitignore` — **never commit it**.
- The server enforces same-origin checks and stores mobile auth in an `HttpOnly; SameSite=Lax` cookie with login rate limiting.
- For remote access away from home, use a private encrypted VPN like **Tailscale** instead of port forwarding.
