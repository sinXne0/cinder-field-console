"""Local upload page for DuckyScript files and optional Discord webhook.

Start it from Payloads -> BadUSB, open the shown URL on the same Wi-Fi, and
drag .duck/.txt files onto the page.  The same page can store a Discord webhook
locally on the device and manually send a saved transcript.  Files are never
executed or uploaded automatically.
"""

from __future__ import annotations

import json
import re
import secrets
import socket
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..config import Paths

PORT = 8081
MAX_BYTES = 256 * 1024
CATEGORIES = ("windows", "linux", "macos", "prank", "general")
CATEGORY_LABELS = {"windows": "Windows", "linux": "Linux", "macos": "macOS",
                   "prank": "Prank", "general": "General"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,80}\.(duck|txt)$", re.IGNORECASE)
WEBHOOK_RE = re.compile(
    r"^https://(?:discord|discordapp)\.com/api/webhooks/\d+/[A-Za-z0-9._-]+$"
)
_state: dict[str, object] = {"server": None, "thread": None, "port": 0,
                             "url": "", "token": ""}


def local_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            return str(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        return "device-ip"


def page_url() -> str:
    url = str(_state.get("url") or "")
    token = str(_state.get("token") or "")
    if url:
        return url + (f"?token={token}" if token else "")
    return f"http://{local_ip()}:{PORT}/"


def _token() -> str:
    return str(_state.get("token") or "")


def active_port() -> int:
    try:
        return int(_state.get("port") or 0) or PORT
    except (TypeError, ValueError):
        return PORT


def running() -> bool:
    return _state.get("server") is not None


def validate_name(name: str) -> str | None:
    name = Path(str(name or "")).name.strip()
    return name if NAME_RE.match(name) else None


def validate_category(category: str) -> str | None:
    value = str(category or "general").strip().lower()
    return value if value in CATEGORIES else None


def save_script(paths: Paths, name: str, content: str,
                category: str = "general") -> tuple[bool, str]:
    safe = validate_name(name)
    if not safe:
        return False, "only .duck or .txt filenames are allowed"
    folder = validate_category(category)
    if not folder:
        return False, "unknown category"
    data = content.encode("utf-8")
    if len(data) > MAX_BYTES:
        return False, "script is larger than 256 KB"
    target = paths.data / "badusb" / "scripts" / folder / safe
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        target.write_text(content, encoding="utf-8")
        target.chmod(0o600)
    except OSError as exc:
        return False, f"could not save {safe}: {exc}"
    return True, f"saved {safe} to {CATEGORY_LABELS[folder]}"


def webhook_file(paths: Paths) -> Path:
    return paths.data / "badusb" / "webhook.txt"


def validate_webhook(url: str) -> str | None:
    url = str(url or "").strip()
    return url if WEBHOOK_RE.match(url) else None


def set_webhook(paths: Paths, url: str) -> tuple[bool, str]:
    if not url.strip():
        try:
            webhook_file(paths).unlink()
        except OSError:
            pass
        return True, "webhook cleared"
    value = validate_webhook(url)
    if not value:
        return False, "expected a Discord webhook URL"
    target = webhook_file(paths)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(value + "\n", encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return True, "webhook saved on this device"


def get_webhook(paths: Paths) -> str:
    try:
        return webhook_file(paths).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def mask_webhook(url: str) -> str:
    if not url:
        return ""
    tail = url.rsplit("/", 1)[-1]
    return "https://discord.com/api/webhooks/…/" + (tail[-4:] if len(tail) > 4 else "****")


def transcript_dir(paths: Paths) -> Path:
    return paths.data / "loot" / "ducky"


def transcript_files(paths: Paths) -> list[Path]:
    try:
        return sorted(transcript_dir(paths).glob("*.log"), reverse=True)
    except OSError:
        return []


def read_transcript(paths: Paths, name: str) -> tuple[Path | None, str]:
    safe = Path(str(name or "")).name
    if not safe or safe != str(name or "") or not safe.endswith(".log"):
        return None, "invalid transcript name"
    base = transcript_dir(paths).resolve()
    target = (base / safe)
    try:
        if target.is_symlink():
            return None, "invalid transcript path"
        resolved = target.resolve()
        if resolved.parent != base or not resolved.is_file():
            return None, "transcript not found"
        return resolved, resolved.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, str(exc)


def send_webhook(url: str, content: str) -> tuple[bool, str]:
    if not validate_webhook(url):
        return False, "webhook not configured"
    body = json.dumps({"content": content[:1950]}).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "CINDER-BadUSB/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            response.read(2048)
            return True, f"sent ({response.status})"
    except Exception as exc:
        return False, str(exc)[:120]


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CINDER Ducky Upload</title>
<style>
:root{color-scheme:dark}body{margin:0;background:#080e0c;color:#e2eee8;
font:16px system-ui,sans-serif;padding:24px}main{width:min(760px,92vw);margin:auto}
h1{color:#70ffb0;font-size:24px;margin:0 0 6px}h2{color:#b7d8c6;font-size:16px;margin:24px 0 8px}
p{color:#9bb5a8;line-height:1.45}.warn{color:#ffd166}.note{font-size:13px;color:#7b9b8b}
#drop{border:2px dashed #335b46;border-radius:14px;padding:34px 20px;text-align:center;
background:#0d1713;cursor:pointer;transition:.15s}#drop.over{border-color:#70ffb0;background:#12251c}
#drop strong{display:block;font-size:19px;color:#e2eee8;margin-bottom:6px}
input{display:none}.row{display:flex;gap:8px;flex-wrap:wrap}
select,input[type=password]{flex:1;min-width:220px;background:#0d1713;border:1px solid #335b46;
border-radius:8px;color:#e2eee8;padding:10px;font:13px ui-monospace,monospace}
button{background:#12251c;border:1px solid #335b46;color:#70ffb0;border-radius:8px;
padding:10px 14px;font-weight:600;cursor:pointer}button:hover{background:#1b3a2b}
#log,#preview{margin-top:12px;white-space:pre-wrap;font:13px ui-monospace,monospace;
color:#70ffb0;background:#0d1713;border:1px solid #1f392c;border-radius:8px;padding:10px;
max-height:260px;overflow:auto}.file{display:flex;align-items:center;justify-content:space-between;
gap:8px;border-bottom:1px solid #1f392c;padding:8px 0}.file span{font:13px ui-monospace,monospace}
</style>
</head>
<body><main>
<h1>CINDER / DuckyScript</h1>
<p>Drag <code>.duck</code>/<code>.txt</code> files below, or configure a Discord
webhook for manual transcript sharing.</p>
<p class="warn">Authorized use only. Files are stored locally and never executed
automatically. Transcripts are sent only when you press Send.</p>

<h2>Save uploads into</h2>
<div class="row"><select id="category">
<option value="windows">Windows</option>
<option value="linux">Linux</option>
<option value="macos">macOS</option>
<option value="prank">Prank</option>
<option value="general" selected>General</option>
</select></div>

<div id="drop"><strong>Drop DuckyScript files here</strong><span class="note">max 256 KB each</span></div>
<input id="file" type="file" multiple accept=".duck,.txt,text/plain">

<h2>Discord webhook (on this device only)</h2>
<div class="row"><input id="webhook" type="password" placeholder="https://discord.com/api/webhooks/…"><button id="save">Save</button><button id="test">Send test</button></div>
<p class="note" id="hookstatus">checking…</p>

<h2>Loot transcripts</h2>
<div id="transcripts"></div>
<div id="log"></div>
<h2>Preview</h2>
<pre id="preview">Select Preview on a transcript.</pre>
</main>
<script>
const drop=document.getElementById('drop'), input=document.getElementById('file'), log=document.getElementById('log');
const hook=document.getElementById('webhook'), hookstatus=document.getElementById('hookstatus');
const transcripts=document.getElementById('transcripts'), preview=document.getElementById('preview');
const category=document.getElementById('category');
const TOKEN=__TOKEN_JSON__;
function tok(url){return url + (url.includes('?')?'&':'?') + 'token=' + encodeURIComponent(TOKEN);}
function note(s){log.textContent += (log.textContent?'\n':'')+s;}
async function upload(file){
  if(!/\.(duck|txt)$/i.test(file.name)){note(`${file.name}: not .duck/.txt`);return;}
  const text=await file.text();
  const r=await fetch(tok('/upload'),{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:file.name,content:text,category:category.value})});
  const data=await r.json().catch(()=>({message:'bad response'}));
  note(`${file.name}: ${data.message||r.status}`); await loadFiles();
}
drop.onclick=()=>input.click();
input.onchange=async()=>{for(const f of input.files) await upload(f); input.value='';};
for(const ev of ['dragenter','dragover']){drop.addEventListener(ev,e=>{e.preventDefault();drop.classList.add('over');});}
for(const ev of ['dragleave','drop']){drop.addEventListener(ev,e=>{e.preventDefault();drop.classList.remove('over');});}
drop.addEventListener('drop',async e=>{for(const f of e.dataTransfer.files) await upload(f);});
async function loadStatus(){
  const d=await fetch(tok('/status')).then(r=>r.json()).catch(()=>({}));
  hookstatus.textContent=d.webhook_set?`configured: ${d.masked}`:'no webhook configured';
}
document.getElementById('save').onclick=async()=>{
  const r=await fetch(tok('/webhook'),{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({url:hook.value.trim()})});
  const d=await r.json().catch(()=>({message:'bad response'}));
  note(`webhook: ${d.message||r.status}`); hook.value=''; await loadStatus();
};
document.getElementById('test').onclick=async()=>{
  const r=await fetch(tok('/webhook/test'),{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  const d=await r.json().catch(()=>({message:'bad response'}));
  note(`test: ${d.message||r.status}`); await loadStatus();
};
async function loadFiles(){
  const rows=await fetch(tok('/transcripts')).then(r=>r.json()).catch(()=>[]);
  transcripts.replaceChildren();
  if(!rows.length){transcripts.textContent='No transcripts yet.';return;}
  for(const row of rows){
    const div=document.createElement('div');div.className='file';
    const span=document.createElement('span');span.textContent=`${row.name}  ${row.size}B`;
    const a=document.createElement('button');a.textContent='Preview';a.onclick=()=>view(row.name);
    const b=document.createElement('button');b.textContent='Send';b.onclick=()=>send(row.name);
    const wrap=document.createElement('div');wrap.className='row';wrap.append(a,b);
    div.append(span,wrap);transcripts.append(div);
  }
}
async function view(name){
  const text=await fetch(tok('/transcript?name='+encodeURIComponent(name))).then(r=>r.text());
  preview.textContent=text;
}
async function send(name){
  if(!confirm(`Send ${name} to the configured webhook?`))return;
  const r=await fetch(tok('/transcripts/send'),{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name})});
  const d=await r.json().catch(()=>({message:'bad response'}));
  note(`send ${name}: ${d.message||r.status}`);
}
loadStatus();loadFiles();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "CINDER-Ducky/1.0"

    def log_message(self, _fmt, *_args):
        return

    def _token_ok(self, parsed=None) -> bool:
        parsed = parsed or urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        supplied = query.get("token", [""])[0] or self.headers.get("X-Cinder-Token", "")
        expected = _token()
        return bool(expected) and secrets.compare_digest(
            str(supplied).encode("utf-8"), str(expected).encode("utf-8"))

    def _send(self, code: int, body: str, content_type: str = "text/html; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BYTES + 8192:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    def do_GET(self):  # noqa: N802
        paths = getattr(self.server, "paths", None)
        parsed = urllib.parse.urlparse(self.path)
        hosted = {
            "/darkseclabz.sh": "prank/darkseclabz.sh",
            "/network-inventory.sh": "network-inventory.sh",
        }
        if parsed.path in hosted and paths is not None:
            path = paths.app / "assets" / "badusb" / hosted[parsed.path]
            try:
                self._send(200, path.read_text(encoding="utf-8"),
                           "text/x-shellscript; charset=utf-8")
            except OSError:
                self._send(404, "not found", "text/plain; charset=utf-8")
        elif parsed.path in ("/", "/index.html"):
            if not self._token_ok(parsed):
                self._send(403, "Open the tokenized upload URL shown in Cinder.",
                           "text/plain; charset=utf-8")
                return
            self._send(200, HTML.replace("__TOKEN_JSON__",
                                         json.dumps(_token())))
        elif not self._token_ok(parsed):
            self._send(403, "token required", "text/plain; charset=utf-8")
        elif parsed.path == "/status":
            webhook = get_webhook(paths) if paths else ""
            self._send(200, json.dumps({
                "webhook_set": bool(webhook),
                "masked": mask_webhook(webhook),
            }), "application/json")
        elif parsed.path == "/transcripts":
            rows = []
            if paths:
                for path in transcript_files(paths):
                    try:
                        rows.append({"name": path.name, "size": path.stat().st_size})
                    except OSError:
                        pass
            self._send(200, json.dumps(rows), "application/json")
        elif parsed.path == "/transcript":
            name = urllib.parse.parse_qs(parsed.query).get("name", [""])[0]
            path, text = read_transcript(paths, name) if paths else (None, "no storage")
            self._send(200 if path is not None else 404, text,
                       "text/plain; charset=utf-8")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def _discard_body(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > 0:
            try:
                self.rfile.read(min(length, 1_000_000))
            except OSError:
                pass

    def do_POST(self):  # noqa: N802
        paths = getattr(self.server, "paths", None)
        route = urllib.parse.urlparse(self.path).path
        if paths is None:
            self._send(503, json.dumps({"message": "no storage"}), "application/json")
            return
        if not self._token_ok(urllib.parse.urlparse(self.path)):
            self._discard_body()
            self._send(403, json.dumps({"ok": False, "message": "token required"}),
                       "application/json")
            return
        if route == "/upload":
            payload = self._json()
            if not isinstance(payload, dict):
                self._send(400, json.dumps({"message": "bad JSON"}), "application/json")
                return
            ok, message = save_script(paths, str(payload.get("name", "")),
                                      str(payload.get("content", "")),
                                      str(payload.get("category", "general")))
            self._send(200 if ok else 400, json.dumps({"ok": ok, "message": message}),
                       "application/json")
        elif route == "/webhook":
            payload = self._json()
            if not isinstance(payload, dict):
                self._send(400, json.dumps({"message": "bad JSON"}), "application/json")
                return
            ok, message = set_webhook(paths, str(payload.get("url", "")))
            self._send(200 if ok else 400,
                       json.dumps({"ok": ok, "message": message}), "application/json")
        elif route == "/webhook/test":
            webhook = get_webhook(paths)
            ok, message = send_webhook(webhook, "CINDER Ducky webhook test")
            self._send(200 if ok else 400,
                       json.dumps({"ok": ok, "message": message}), "application/json")
        elif route == "/transcripts/send":
            payload = self._json()
            name = str(payload.get("name", "")) if isinstance(payload, dict) else ""
            path, text = read_transcript(paths, name)
            if path is None:
                self._send(404, json.dumps({"ok": False, "message": text}),
                           "application/json")
                return
            ok, message = send_webhook(get_webhook(paths), text)
            self._send(200 if ok else 400,
                       json.dumps({"ok": ok, "message": message}), "application/json")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")


def start(paths: Paths, host: str = "0.0.0.0", port: int = PORT) -> str:
    stop()
    server = None
    last_error = "no free port"
    for candidate in range(int(port), min(65535, int(port) + 4) + 1):
        try:
            server = ThreadingHTTPServer((host, candidate), Handler)
            break
        except OSError as exc:
            last_error = str(exc)
    if server is None:
        raise OSError(f"ducky upload page could not bind: {last_error}")
    server.daemon_threads = True
    server.paths = paths  # type: ignore[attr-defined]
    actual = int(server.server_address[1])
    token = secrets.token_urlsafe(12)
    url = f"http://{local_ip()}:{actual}/"
    thread = threading.Thread(target=server.serve_forever,
                              name="cinder-ducky-upload", daemon=True)
    thread.start()
    _state.update({"server": server, "thread": thread, "port": actual,
                   "url": url, "token": token})
    return page_url()


def stop() -> None:
    server = _state.get("server")
    if server is not None:
        try:
            server.shutdown()
            server.server_close()
        except OSError:
            pass
    _state.update({"server": None, "thread": None, "port": 0, "url": "",
                   "token": ""})
