"""Local tools available to the personal AI agent."""

from __future__ import annotations

import ast
import datetime
import ipaddress
import math
import operator
import re
import socket
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from ddgs import DDGS

from pc_tools import PC_TOOL_REGISTRY
from gui_tools import GUI_TOOL_REGISTRY

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
NOTES_DIR = DATA_DIR / "notes"
NOTES_DIR.mkdir(parents=True, exist_ok=True)


def _slugify(title: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._ -]+", "", title).strip()
    cleaned = re.sub(r"\s+", "-", cleaned).strip(".-")
    return (cleaned[:80] or "note").lower()


def _safe_note_path(title: str) -> Path:
    slug = _slugify(title)
    path = (NOTES_DIR / f"{slug}.md").resolve()
    if NOTES_DIR.resolve() not in path.parents:
        raise ValueError("Invalid note title.")
    return path


def _is_public_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    hostname = parsed.hostname
    if hostname.lower() in ("localhost", "localhost.localdomain"):
        return False
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                return False
        except ValueError:
            return False
    return True


def search_web(query: str) -> str:
    """Search the internet for a query and return the top results with links and snippets."""
    query = (query or "").strip()
    if not query:
        return "Error: search query cannot be empty."
    results = DDGS().text(query, max_results=5)
    if not results:
        return "No results found."
    lines = []
    for i, r in enumerate(results, 1):
        title = r.get("title", "Untitled")
        href = r.get("href", "")
        body = r.get("body", "")
        lines.append(f"{i}. {title}\n   URL: {href}\n   {body}")
    return "\n".join(lines)


def fetch_page(url: str) -> str:
    """Fetch a public web page by URL and return its readable text content."""
    url = (url or "").strip()
    if not url:
        return "Error: URL cannot be empty."
    if not url.startswith(("http://", "https://")):
        return "Error: Only http:// and https:// URLs are allowed."
    if not _is_public_url(url):
        return "Error: Refusing to fetch non-public or unresolvable host."

    resp = requests.get(
        url,
        timeout=12,
        headers={"User-Agent": "Mozilla/5.0 (compatible; LocalPersonalAgent/1.0)"},
        allow_redirects=True,
    )
    if not _is_public_url(resp.url):
        return "Error: Redirect target is not a public host."
    resp.raise_for_status()

    content_type = resp.headers.get("content-type", "")
    if "html" in content_type or not content_type:
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text)
    else:
        text = resp.text.strip()

    if not text:
        return "Page returned no readable text."
    return text[:6000]


def get_current_time() -> str:
    """Get the current local date, day of week, and time on the user's computer."""
    now = datetime.datetime.now().astimezone()
    return now.strftime("%A, %B %d, %Y at %I:%M:%S %p %Z (UTC%z)")


_SAFE_OPS: dict[type[ast.AST], Callable[..., Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS: dict[str, Any] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "degrees": math.degrees,
    "radians": math.radians,
    "ceil": math.ceil,
    "floor": math.floor,
    "factorial": math.factorial,
    "pi": math.pi,
    "e": math.e,
}


def _eval_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id in _SAFE_FUNCS:
        val = _SAFE_FUNCS[node.id]
        if isinstance(val, (int, float)):
            return val
        raise ValueError(f"'{node.id}' must be called as a function.")
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent is too large.")
        return _SAFE_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return _SAFE_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _SAFE_FUNCS.get(node.func.id)
        if not callable(fn):
            raise ValueError(f"Unsupported function: {node.func.id}")
        args = [_eval_node(a) for a in node.args]
        return fn(*args)
    raise ValueError("Unsupported expression.")


def calculate(expression: str) -> str:
    """Safely evaluate a mathematical expression (supports +, -, *, /, **, sqrt, sin, cos, log, pi, e, etc.)."""
    expr = (expression or "").strip()
    if not expr:
        return "Error: expression cannot be empty."
    if len(expr) > 200:
        return "Error: expression is too long."
    expr = expr.replace("^", "**").replace(",", "")
    tree = ast.parse(expr, mode="eval")
    result = _eval_node(tree)
    if isinstance(result, float) and result.is_integer():
        return str(int(result))
    return str(result)


def save_note(title: str, content: str) -> str:
    """Save or overwrite a personal markdown note stored locally in the agent's notes folder."""
    title = (title or "").strip()
    if not title:
        return "Error: note title cannot be empty."
    path = _safe_note_path(title)
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    body = f"# {title}\n\n_Updated: {timestamp}_\n\n{(content or '').strip()}\n"
    path.write_text(body, encoding="utf-8")
    return f"Saved note '{title}' as {path.name}."


def read_note(title: str) -> str:
    """Read a previously saved personal note by title or filename."""
    title = (title or "").strip()
    if not title:
        return "Error: note title cannot be empty."
    # Allow passing exact filename slug too
    candidate = title[:-3] if title.lower().endswith(".md") else title
    path = _safe_note_path(candidate)
    if not path.exists():
        return f"No note found matching '{title}'."
    return path.read_text(encoding="utf-8")[:6000]


def list_notes() -> str:
    """List all saved personal notes in the agent's local notes folder."""
    files = sorted(NOTES_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return "No saved notes yet."
    lines = []
    for f in files:
        stat = f.stat()
        dt = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
        first_line = ""
        try:
            first_line = f.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()
        except Exception:
            first_line = f.stem
        lines.append(f"- {first_line} ({f.name}, updated {dt})")
    return "\n".join(lines)


TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "search_web": {
        "func": search_web,
        "label": "Web Search",
        "description": "Search the web via DuckDuckGo for current info.",
        "default_enabled": True,
    },
    "fetch_page": {
        "func": fetch_page,
        "label": "Read Web Page",
        "description": "Fetch and read readable text from a public URL.",
        "default_enabled": True,
    },
    "get_current_time": {
        "func": get_current_time,
        "label": "Date & Time",
        "description": "Check your computer's local date, day, and time.",
        "default_enabled": True,
    },
    "calculate": {
        "func": calculate,
        "label": "Calculator",
        "description": "Evaluate math expressions safely.",
        "default_enabled": True,
    },
    "save_note": {
        "func": save_note,
        "label": "Save Note",
        "description": "Save a local markdown note in data/notes.",
        "default_enabled": True,
    },
    "read_note": {
        "func": read_note,
        "label": "Read Note",
        "description": "Read a saved note from data/notes.",
        "default_enabled": True,
    },
    "list_notes": {
        "func": list_notes,
        "label": "List Notes",
        "description": "List all saved local notes.",
        "default_enabled": True,
    },
}


def get_tool_metadata() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for name, info in TOOL_REGISTRY.items():
        items.append(
            {
                "name": name,
                "label": info["label"],
                "description": info["description"],
                "default_enabled": info["default_enabled"],
                "category": "general",
                "risk": "none",
            }
        )
    for name, info in PC_TOOL_REGISTRY.items():
        items.append(
            {
                "name": name,
                "label": info["label"],
                "description": info["description"],
                "default_enabled": info["default_enabled"],
                "category": "pc",
                "risk": info["risk"],
            }
        )
    for name, info in GUI_TOOL_REGISTRY.items():
        items.append(
            {
                "name": name,
                "label": info["label"],
                "description": info["description"],
                "default_enabled": info["default_enabled"],
                "category": "gui",
                "risk": info["risk"],
            }
        )
    return items


def get_enabled_callables(enabled_names: list[str] | None) -> tuple[dict[str, Callable[..., Any]], list[Callable[..., Any]]]:
    combined = {**TOOL_REGISTRY, **PC_TOOL_REGISTRY, **GUI_TOOL_REGISTRY}
    if enabled_names is None:
        names = [k for k, v in combined.items() if v["default_enabled"]]
    else:
        names = [n for n in enabled_names if n in combined]
    mapping = {n: combined[n]["func"] for n in names}
    return mapping, list(mapping.values())


def is_pc_tool(name: str) -> bool:
    return name in PC_TOOL_REGISTRY or name in GUI_TOOL_REGISTRY


def is_gui_tool(name: str) -> bool:
    return name in GUI_TOOL_REGISTRY


def get_notes_payload() -> list[dict[str, Any]]:
    files = sorted(NOTES_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    notes = []
    for f in files:
        content = f.read_text(encoding="utf-8")
        first_line = content.splitlines()[0].lstrip("# ").strip() if content else f.stem
        notes.append(
            {
                "filename": f.name,
                "title": first_line or f.stem,
                "content": content,
                "updated_at": datetime.datetime.fromtimestamp(f.stat().st_mtime).isoformat(),
            }
        )
    return notes


def delete_note_file(filename: str) -> bool:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return False
    if not filename.endswith(".md"):
        return False
    path = (NOTES_DIR / filename).resolve()
    if NOTES_DIR.resolve() not in path.parents or not path.exists():
        return False
    path.unlink()
    return True
