"""Native Chrome DevTools Protocol (CDP) browser bridge using httpx + websockets.

Works with Chrome, Microsoft Edge, or Brave started with
`--remote-debugging-port=9222` on loopback only. Never reads password values.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote_plus

import httpx
import websockets

_INSPECT_JS = r"""(() => {
  const vw = window.innerWidth || 0, vh = window.innerHeight || 0;
  const out = [];
  const sel = 'a[href], button, input, textarea, select, [role="button"], [role="link"], [role="tab"], [role="menuitem"], summary';
  for (const el of document.querySelectorAll(sel)) {
    if (out.length >= 35) break;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'input' && (type === 'hidden' || type === 'password')) continue;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') < 0.05) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.right < 0 || r.top > vh || r.left > vw) continue;
    const aria = el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('placeholder') || '';
    const rawTxt = el.innerText || ((tag === 'input' && (type === 'submit' || type === 'button' || type === 'reset')) ? (el.value || '') : '');
    const txt = rawTxt.replace(/\s+/g, ' ').trim();
    const label = (aria || txt || el.getAttribute('name') || el.id || tag).slice(0, 70);
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'input' ? (type || 'input') : tag);
    out.push({
      i: out.length + 1,
      role,
      label,
      x: Math.round(r.left + r.width / 2),
      y: Math.round(r.top + r.height / 2),
      w: Math.round(r.width),
      h: Math.round(r.height),
    });
  }
  return { url: location.href, title: document.title, vw, vh, elements: out };
})()"""

_EXTRACT_JS = r"""(() => {
  const headings = [...document.querySelectorAll('h1, h2, h3')].slice(0, 12)
    .map(h => h.innerText.replace(/\s+/g, ' ').trim()).filter(Boolean);
  const errors = [...document.querySelectorAll('[role="alert"], .error, .invalid-feedback, [aria-invalid="true"]')]
    .slice(0, 8).map(e => (e.innerText || e.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim()).filter(Boolean);
  const clone = document.body ? document.body.cloneNode(true) : null;
  let text = '';
  if (clone) {
    clone.querySelectorAll('script, style, noscript, svg, input[type="password"]').forEach(n => n.remove());
    text = (clone.innerText || '').replace(/[ \t]+/g, ' ').replace(/\n{3,}/g, '\n\n').trim().slice(0, 1800);
  }
  return { url: location.href, title: document.title, headings, errors, text };
})()"""


def _locate_and_prepare_js(query: str, for_fill: bool = False) -> str:
    q_json = json.dumps(query.strip())
    mode = "true" if for_fill else "false"
    return f"""(() => {{
  const q = {q_json}.toLowerCase();
  const forFill = {mode};
  const sel = forFill
    ? 'input:not([type="hidden"]):not([type="password"]), textarea, [contenteditable="true"], select'
    : 'a[href], button, input:not([type="hidden"]):not([type="password"]), textarea, select, [role="button"], [role="link"], [role="tab"], [role="menuitem"], summary';
  let best = null, bestScore = 0;
  for (const el of document.querySelectorAll(sel)) {{
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const candidates = [
      el.getAttribute('aria-label') || '',
      el.getAttribute('placeholder') || '',
      el.getAttribute('title') || '',
      el.getAttribute('name') || '',
      el.id ? '#' + el.id : '',
      el.innerText || '',
    ].map(s => s.replace(/\\s+/g, ' ').trim().toLowerCase()).filter(Boolean);
    let score = 0;
    for (const c of candidates) {{
      if (c === q) score = Math.max(score, 100);
      else if (c.startsWith(q)) score = Math.max(score, 80);
      else if (c.includes(q)) score = Math.max(score, 60);
    }}
    if (score > bestScore) {{ bestScore = score; best = el; }}
  }}
  if (!best && (q.startsWith('#') || q.startsWith('.') || q.includes('['))) {{
    try {{ best = document.querySelector({q_json}); }} catch (_) {{}}
  }}
  if (!best) return {{ found: false }};
  const tag = best.tagName.toLowerCase();
  const type = (best.getAttribute('type') || '').toLowerCase();
  if (tag === 'input' && type === 'password') return {{ found: false, password: true }};
  best.scrollIntoView({{ block: 'center', inline: 'center', behavior: 'instant' }});
  if (forFill) {{
    best.focus();
    if ('value' in best) {{
      best.value = '';
      best.dispatchEvent(new Event('input', {{ bubbles: true }}));
    }}
  }}
  const r = best.getBoundingClientRect();
  return {{
    found: true,
    x: Math.round(r.left + r.width / 2),
    y: Math.round(r.top + r.height / 2),
    label: (best.getAttribute('aria-label') || best.innerText || best.getAttribute('placeholder') || tag).trim().slice(0, 60),
  }};
}})()"""


def _scroll_to_js(query: str) -> str:
    q_json = json.dumps(query.strip().lower())
    return f"""(() => {{
  const q = {q_json};
  for (const el of document.querySelectorAll('h1,h2,h3,h4,p,li,a,button,label,div,section')) {{
    const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
    if (txt && txt.includes(q) && el.offsetHeight > 0) {{
      el.scrollIntoView({{ block: 'center', behavior: 'smooth' }});
      return {{ scrolled: true, preview: txt.slice(0, 80) }};
    }}
  }}
  return {{ scrolled: false }};
}})()"""


class BrowserError(RuntimeError):
    pass


class BrowserController:
    """Async CDP client restricted strictly to loopback debugging ports."""

    def __init__(self, port: int = 9222, timeout_s: float = 4.0):
        if not 1 <= int(port) <= 65535:
            raise ValueError("Invalid CDP port")
        self.port = int(port)
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.timeout_s = timeout_s
        self._cmd_id = 0

    async def _http(self, method: str, path: str, *, timeout: float | None = None):
        async with httpx.AsyncClient(timeout=timeout or self.timeout_s) as client:
            resp = await client.request(method, f"{self.base_url}{path}")
            resp.raise_for_status()
            return resp.json() if resp.headers.get("content-type", "").startswith("application/json") else resp.text

    async def is_available(self) -> bool:
        try:
            _reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", self.port), timeout=0.15)
            writer.close()
            await writer.wait_closed()
        except Exception:
            return False
        try:
            await self._http("GET", "/json/version", timeout=0.35)
            return True
        except Exception:
            return False

    async def list_tabs(self) -> list[dict]:
        raw = await self._http("GET", "/json/list")
        pages = [
            t for t in raw
            if isinstance(t, dict)
            and t.get("type") == "page"
            and not str(t.get("url", "")).startswith("devtools://")
        ]
        return [
            {
                "index": i,
                "id": t.get("id", ""),
                "title": (t.get("title") or "Untitled")[:80],
                "url": str(t.get("url") or "")[:160],
                "ws": t.get("webSocketDebuggerUrl", ""),
            }
            for i, t in enumerate(pages, 1)
        ]

    async def active_tab(self) -> dict | None:
        tabs = await self.list_tabs()
        return tabs[0] if tabs else None

    async def _cdp(self, ws_url: str, method: str, params: dict | None = None) -> dict:
        if not ws_url or not ws_url.startswith(("ws://127.0.0.1:", "ws://localhost:")):
            raise BrowserError("Refused non-loopback CDP websocket URL.")
        self._cmd_id += 1
        cid = self._cmd_id
        async with websockets.connect(ws_url, open_timeout=self.timeout_s, close_timeout=1.0, max_size=4 << 20) as ws:
            await ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == cid:
                    if "error" in msg:
                        raise BrowserError(msg["error"].get("message", "CDP command failed"))
                    return msg.get("result", {})

    async def _eval(self, ws_url: str, expression: str):
        res = await self._cdp(
            ws_url,
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": False},
        )
        if "exceptionDetails" in res:
            raise BrowserError("Page evaluation failed")
        return res.get("result", {}).get("value")

    async def context_summary(self) -> str:
        """Compact read-only summary for the planner when CDP is connected."""
        if not await self.is_available():
            return ""
        try:
            tabs = await self.list_tabs()
            if not tabs:
                return ""
            cur = tabs[0]
            return f"Browser CDP connected ({len(tabs)} tab(s)); active: {cur['title']!r} ({cur['url']})"
        except Exception:
            return ""

    async def execute(self, op: str, args: dict) -> str:
        if not await self.is_available():
            raise BrowserError(
                f"Browser CDP is not running on port {self.port}. Click 'Launch AI Browser' or use click/type/press."
            )
        if op == "tabs":
            tabs = await self.list_tabs()
            if not tabs:
                return "No open browser tabs."
            return "Open tabs:\n" + "\n".join(f"#{t['index']}: {t['title']} ({t['url']})" for t in tabs)

        if op == "new_tab":
            url = args.get("url") or "about:blank"
            target = await self._http("PUT", f"/json/new?{quote_plus(url, safe=':/?=&')}")
            return f"Opened new tab: {target.get('url', url)}"

        if op == "search":
            q = quote_plus(args["text"])
            url = f"https://www.google.com/search?q={q}"
            await self._http("PUT", f"/json/new?{url}")
            return f"Searched in new tab: {args['text']}"

        if op == "tab":
            query = args["text"].strip()
            tabs = await self.list_tabs()
            match = None
            if query.isdigit():
                idx = int(query)
                match = next((t for t in tabs if t["index"] == idx), None)
            if match is None:
                ql = query.lower()
                match = next((t for t in tabs if ql in t["title"].lower() or ql in t["url"].lower()), None)
            if match is None:
                raise BrowserError(f"No tab matching {query!r}")
            await self._http("GET", f"/json/activate/{match['id']}")
            return f"Switched to tab #{match['index']}: {match['title']}"

        tab = await self.active_tab()
        if tab is None:
            if op == "open":
                await self._http("PUT", f"/json/new?{quote_plus(args['url'], safe=':/?=&')}")
                return f"Opened {args['url']}"
            raise BrowserError("No active browser tab.")

        if op == "close_tab":
            await self._http("GET", f"/json/close/{tab['id']}")
            return f"Closed tab: {tab['title']}"

        ws = tab["ws"]
        if op == "open":
            await self._cdp(ws, "Page.navigate", {"url": args["url"]})
            return f"Navigated active tab to {args['url']}"
        if op == "reload":
            await self._cdp(ws, "Page.reload", {"ignoreCache": False})
            return f"Reloaded {tab['title']}"
        if op in {"back", "forward"}:
            hist = await self._cdp(ws, "Page.getNavigationHistory")
            idx = hist.get("currentIndex", 0)
            entries = hist.get("entries", [])
            nxt = idx - 1 if op == "back" else idx + 1
            if not 0 <= nxt < len(entries):
                return f"Cannot go {op}: at history boundary."
            await self._cdp(ws, "Page.navigateToHistoryEntry", {"entryId": entries[nxt]["id"]})
            return f"Navigated {op} to {entries[nxt].get('url', '')}"
        if op == "inspect":
            data = await self._eval(ws, _INSPECT_JS)
            if not isinstance(data, dict):
                return "No DOM elements returned."
            elems = data.get("elements") or []
            lines = [f"Page: {data.get('title', '')} ({data.get('url', '')}) viewport {data.get('vw')}x{data.get('vh')}"]
            for e in elems:
                lines.append(f"[{e['i']}] {e['role']} {e['label']!r} center=({e['x']},{e['y']}) size={e['w']}x{e['h']}")
            return "\n".join(lines)
        if op == "extract":
            data = await self._eval(ws, _EXTRACT_JS)
            if not isinstance(data, dict):
                return "No page content returned."
            parts = [f"Page: {data.get('title', '')} ({data.get('url', '')})"]
            if data.get("headings"):
                parts.append("Headings: " + " | ".join(data["headings"]))
            if data.get("errors"):
                parts.append("Alerts/Errors: " + " | ".join(data["errors"]))
            if data.get("text"):
                parts.append("Text:\n" + data["text"])
            return "\n".join(parts)
        if op == "click":
            hit = await self._eval(ws, _locate_and_prepare_js(args["text"], for_fill=False))
            if not isinstance(hit, dict) or not hit.get("found"):
                raise BrowserError(f"Element {args['text']!r} not found on page.")
            x, y = float(hit["x"]), float(hit["y"])
            await self._cdp(ws, "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
            await self._cdp(ws, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
            await self._cdp(ws, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
            return f"Clicked web element {hit.get('label', args['text'])!r} at ({hit['x']}, {hit['y']})"
        if op == "fill":
            hit = await self._eval(ws, _locate_and_prepare_js(args["target"], for_fill=True))
            if isinstance(hit, dict) and hit.get("password"):
                raise BrowserError("Refused filling password field automatically; let the user enter passwords.")
            if not isinstance(hit, dict) or not hit.get("found"):
                raise BrowserError(f"Input field {args['target']!r} not found on page.")
            await self._cdp(ws, "Input.insertText", {"text": args["text"]})
            return f"Filled {hit.get('label', args['target'])!r}"
        if op == "scroll_to":
            res = await self._eval(ws, _scroll_to_js(args["text"]))
            if isinstance(res, dict) and res.get("scrolled"):
                return f"Scrolled to {res.get('preview', args['text'])!r}"
            return f"Text {args['text']!r} not found to scroll to."
        raise BrowserError(f"Unsupported web op: {op}")


def find_browser_executable(preferred: str = "auto") -> str | None:
    if sys.platform == "win32":
        candidates = []
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        paths = {
            "edge": [
                Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ],
            "chrome": [
                Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe",
            ],
            "brave": [
                Path(pf) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                Path(local) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            ],
        }
        order = [preferred] if preferred in paths else ["edge", "chrome", "brave"]
        for name in order:
            for p in paths[name]:
                if p.is_file():
                    return str(p)
        return None
    if sys.platform == "darwin":
        for p in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ):
            if Path(p).is_file():
                return p
        return None
    for exe in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
        found = shutil.which(exe)
        if found:
            return found
    return None


def launch_debug_browser(port: int = 9222, url: str = "about:blank", preferred: str = "auto") -> str:
    """Launch a Chromium browser with loopback CDP debugging in an isolated profile."""
    from .commands import _valid_web_url

    p = int(port)
    if not 1024 <= p <= 65535:
        raise BrowserError("CDP port must be between 1024 and 65535.")
    target_url = "about:blank"
    if url and url != "about:blank":
        valid = _valid_web_url(url)
        if not valid:
            raise BrowserError("Refused launching browser with an unsafe initial URL.")
        target_url = valid
    exe = find_browser_executable(preferred)
    if not exe:
        raise BrowserError("No Chrome, Edge, or Brave installation found.")
    profile_dir = Path.home() / ".freefall" / "browser-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        exe,
        f"--remote-debugging-port={p}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        target_url,
    ]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Launched {Path(exe).name} with CDP on 127.0.0.1:{p}."
