from __future__ import annotations

import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from .actions import put
from .web import _safe_name, mark_from_outside

_BLOCK = 256 * 1024
_MAX_TEXT = 100_000


@dataclass
class Shared:
    path: Path
    name: str
    key: str = field(default_factory=lambda: secrets.token_urlsafe(9))
    downloads: int = 0


def addresses() -> list[str]:
    previews: dict[str, None] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            previews[s.getsockname()[0]] = None
        except OSError:
            pass
    try:
        previews.update(dict.fromkeys(socket.gethostbyname_ex(socket.gethostname())[2]))
    except OSError:
        pass
    return [ip for ip in previews if (d := ipaddress.ip_address(ip)).is_private and not d.is_loopback and not d.is_link_local]


class Bridge:
    def __init__(self, ip: str, files: list[Path], folder: Path, on_received: Callable[[Path], None] = lambda _r: None,
                 on_change: Callable[[], None] = lambda: None, to_plain_text: Callable[[str], None] = lambda _t: None) -> None:
        self.shared_files = [Shared(a, a.name) for a in files]
        self.folder = folder
        self.on_received, self.on_change, self.to_plain_text = on_received, on_change, to_plain_text
        self.text = ""
        self.phones: dict[str, str] = {}
        self.uploading: dict[int, tuple[str, float]] = {}
        self._lock = threading.Lock()
        self._secret = secrets.token_urlsafe(16)
        bridge = self

        class Handler(_Handler):
            pass

        Handler.bridge = bridge
        self.server = ThreadingHTTPServer((ip, 0), Handler)
        self.server.handle_error = lambda *_: None
        self.server.daemon_threads = True
        self.host = f"{ip}:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def link(self) -> str:
        return f"http://{self.host}/#{self._secret}"

    def new_link(self) -> str:
        with self._lock:
            self._secret = secrets.token_urlsafe(16)
        return self.link

    def link_up(self, secret: str, name: str) -> str | None:
        with self._lock:
            if not hmac.compare_digest(secret.encode(), self._secret.encode()):
                return None
            self._secret = secrets.token_urlsafe(16)
            cookie = secrets.token_urlsafe(24)
            self.phones[cookie] = name
        self.on_change()
        return cookie

    def disconnect_all(self) -> None:
        self.phones.clear()
        self.new_link()
        self.on_change()

    def close_it(self) -> None:
        self.phones.clear()
        threading.Thread(target=lambda: (self.server.shutdown(), self.server.server_close()), daemon=True).start()


def _model(agent: str) -> str:
    for pattern, name in ((r"iPhone", "iPhone"), (r"iPad", "iPad"), (r"Android[^;)]*; ([^;)]+?)(?: Build|[;)])", ""), (r"Android", "Android")):
        if m := re.search(pattern, agent):
            model = name or m[1].strip()
            return "Android" if model in ("K", "Mobile") else model[:40]
    return "Another device"


class _Handler(BaseHTTPRequestHandler):
    bridge: Bridge
    protocol_version = "HTTP/1.1"
    timeout = 60
    _unread = True
    server_version, sys_version = "Alidade", ""

    def log_message(self, *_: object) -> None:
        pass

    def _respond(self, code: int, body: bytes = b"", kind: str = "text/plain; charset=utf-8", **headers: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self._safe_ones()
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        if code >= 400:
            if self.command == "POST" and self._unread:
                self._body(_BLOCK)
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _safe_ones(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

    def _cookie(self) -> str:
        m = re.search(r"(?:^|;\s*)phone=([\w-]+)", self.headers.get("Cookie", ""))
        return m[1] if m and m[1] in self.bridge.phones else ""

    def _from_here(self) -> bool:
        source = self.headers.get("Origin")
        return self.headers.get("Host") == self.bridge.host and (source is None or source == f"http://{self.bridge.host}")

    def _body(self, maximum: int) -> bytes | None:
        length, self._unread = self.headers.get("Content-Length", ""), False
        return self.rfile.read(int(length)) if length.isdigit() and int(length) <= maximum else None

    def do_GET(self) -> None:
        if not self._from_here():
            return self._respond(403)
        if self.path == "/":
            return self._respond(200, _PAGE.encode(), "text/html; charset=utf-8")
        if not self._cookie():
            return self._respond(401)
        if self.path == "/state":
            p = self.bridge
            listing = [{"key": c.key, "name": c.name, "byte_count": c.path.stat().st_size} for c in p.shared_files if c.path.is_file()]
            return self._respond(200, json.dumps({"files": listing, "text": p.text}).encode(), "application/json")
        if m := re.fullmatch(r"/download/([\w-]+)", self.path):
            c = next((c for c in self.bridge.shared_files if hmac.compare_digest(c.key, m[1])), None)
            if c is not None:
                return self._fetch(c)
        self._respond(404)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        self._unread = True
        if not self._from_here():
            return self._respond(403)
        if self.path == "/link":
            body = self._body(200)
            cookie = self.bridge.link_up(body.decode("ascii", "replace"), _model(self.headers.get("User-Agent", ""))) if body else None
            if cookie is None:
                return self._respond(401)
            return self._respond(204, Set_Cookie=f"phone={cookie}; HttpOnly; SameSite=Strict; Path=/")
        if not self._cookie():
            return self._respond(401)
        if self.path == "/text":
            body = self._body(_MAX_TEXT)
            if body is None:
                return self._respond(413)
            self.bridge.to_plain_text(body.decode("utf-8", "replace"))
            return self._respond(204)
        if self.path == "/upload":
            return self._raise_it()
        self._respond(404)

    def _fetch(self, c: Shared) -> None:
        try:
            file = c.path.open("rb")
        except OSError:
            return self._respond(404)
        with file:
            total = os.fstat(file.fileno()).st_size
            start_at, until = 0, total - 1
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            partial = bool(m and (m[1] or m[2]) and total)
            if partial:
                if m[1]:
                    start_at, until = int(m[1]), min(int(m[2]) if m[2] else total - 1, total - 1)
                else:
                    start_at = max(0, total - int(m[2]))
                if start_at > until:
                    return self._respond(416, Content_Range=f"bytes */{total}")
            self.send_response(206 if partial else 200)
            kind = mimetypes.guess_type(c.name)[0] or "application/octet-stream"
            self.send_header("Content-Type", kind if kind.startswith(("image/", "video/", "audio/")) and "svg" not in kind else "application/octet-stream")
            self.send_header("Content-Length", str(until - start_at + 1))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(c.name, safe='')}")
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {start_at}-{until}/{total}")
            self._safe_ones()
            self.end_headers()
            if self.command == "HEAD":
                return
            file.seek(start_at)
            remaining = until - start_at + 1
            try:
                while remaining > 0 and (data := file.read(min(_BLOCK, remaining))) and self._cookie():
                    self.wfile.write(data)
                    remaining -= len(data)
            except OSError:
                remaining = -1
            if remaining:
                self.close_connection = True
            elif until == total - 1:
                c.downloads += 1
                self.bridge.on_change()

    def _raise_it(self) -> None:
        p = self.bridge
        length, self._unread = self.headers.get("Content-Length", ""), False
        if not length.isdigit():
            return self._respond(411)
        total = int(length)
        name = _safe_name(unquote(self.headers.get("X-Name", "")), "from phone")
        try:
            p.folder.mkdir(parents=True, exist_ok=True)
            if total > shutil.disk_usage(p.folder).free - 500_000_000:
                return self._respond(507)
        except OSError:
            return self._respond(500)
        temporary = p.folder / f".{secrets.token_hex(8)}.receiving"
        yo = threading.get_ident()
        integer = False
        try:
            with temporary.open("xb") as output:
                remaining = total
                while remaining > 0 and self._cookie():
                    data = self.rfile.read(min(_BLOCK, remaining))
                    if not data:
                        break
                    output.write(data)
                    remaining -= len(data)
                    p.uploading[yo] = (name, 1 - remaining / total)
            integer = remaining == 0
            if integer:
                final = put(temporary, p.folder / name)
                mark_from_outside(final)
        except OSError:
            integer = False
        finally:
            p.uploading.pop(yo, None)
            temporary.unlink(missing_ok=True)
        if not integer:
            return self._respond(500)
        self._respond(204)
        p.on_received(final)


_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Alidade</title><style>
:root{color-scheme:light dark;--f:#f4f5f7;--t:#1f2328;--c:#fff;--g:#6b7178;--b:#dfe3e8;--a:#3c63e6}
@media(prefers-color-scheme:dark){:root{--f:#15171a;--t:#e8eaed;--c:#1f2226;--g:#9aa0a6;--b:#30343a;--a:#4f7cff}}
*{box-sizing:border-box}body{margin:0;background:var(--f);color:var(--t);font:17px/1.45 system-ui,sans-serif}
main{max-width:560px;margin:auto;padding:20px 16px 48px}h1{font-size:24px;margin:8px 0 16px}h2{font-size:17px;margin:26px 0 10px}
.b{display:block;width:100%;padding:16px;border:0;border-radius:14px;background:var(--a);color:#fff;font:600 17px system-ui;text-align:center;text-decoration:none}
.s{background:var(--c);color:var(--t);border:1px solid var(--b)}.f{display:flex;gap:12px;align-items:center;background:var(--c);border:1px solid var(--b);border-radius:14px;padding:12px 14px;margin:8px 0;color:inherit;text-decoration:none}
.f div{flex:1;min-width:0;overflow-wrap:anywhere}.f small,.g{color:var(--g);font-size:14px}.f b{color:var(--a)}
progress{width:100%;height:6px;accent-color:var(--a)}textarea{width:100%;min-height:80px;border-radius:14px;border:1px solid var(--b);background:var(--c);color:var(--t);padding:12px;font:inherit;margin-bottom:8px}
input[type=file]{position:absolute;opacity:0;width:1px;height:1px}input:focus-visible+label{outline:3px solid var(--a);outline-offset:3px}[hidden]{display:none!important}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;margin:0;user-select:all}
</style><main><h1 id="title" aria-live="polite">Connecting…</h1><p id="help" class="g"></p><div id="main" hidden>
<input type="file" id="choose" multiple><label class="b" for="choose">Send to the PC</label><div id="uploads" aria-live="polite"></div>
<section id="area" hidden><h2>For this phone</h2><div id="list"></div></section>
<section id="textbox" hidden><h2>Text from the PC</h2><div class="f"><pre id="received"></pre></div></section>
<h2><label for="text">Send a text or link</label></h2><textarea id="text"></textarea><button class="b s" id="send">Send text</button></div></main><script>
const $=i=>document.getElementById(i),size=n=>n>=1e9?(n/1e9).toFixed(2)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':Math.ceil(n/1e3)+' KB';
function finish(t,a){$('title').textContent=t;$('help').textContent=a||'';$('main').hidden=true}
async function start(){const s=location.hash.slice(1);history.replaceState(null,'','/');
 if(s){const r=await fetch('/link',{method:'POST',body:s});if(!r.ok&&!(await fetch('/state')).ok)return finish('This code no longer works','Press “Connect another phone” on the PC and scan again.')}
 poll()}
let before='';async function poll(){let r;try{r=await fetch('/state')}catch(e){return finish('Disconnected','The window on the PC was closed, or the phone is no longer on the same Wi-Fi.')}
 if(!r.ok)return finish('Disconnected','Scan the code on the PC again.');
 const d=await r.json(),j=JSON.stringify(d);$('title').textContent='Connected';$('main').hidden=false;
 if(j!==before){before=j;$('area').hidden=!d.files.length;$('list').replaceChildren(...d.files.map(a=>{const e=document.createElement('a');e.className='f';e.href='/download/'+a.key;e.download=a.name;
  const x=document.createElement('div');x.textContent=a.name;const p=document.createElement('small');p.textContent=size(a.byte_count);x.append(document.createElement('br'),p);const b=document.createElement('b');b.textContent='Save';e.append(x,b);return e}));
  $('textbox').hidden=!d.text;$('received').textContent=d.text}
 setTimeout(poll,2500)}
const queue=[];let busy=false;
$('choose').onchange=e=>{for(const a of e.target.files){const f=document.createElement('div');f.className='f';const x=document.createElement('div');x.textContent=a.name;const p=document.createElement('progress');p.max=1;p.value=0;p.setAttribute('aria-label',a.name);const b=document.createElement('small');b.textContent='Waiting';x.append(p);f.append(x,b);$('uploads').append(f);queue.push([a,p,b])}e.target.value='';upload()};
function upload(){if(busy||!queue.length)return;busy=true;const[a,p,b]=queue.shift(),x=new XMLHttpRequest();x.open('POST','/upload');x.setRequestHeader('X-Name',encodeURIComponent(a.name));x.setRequestHeader('Content-Type','application/octet-stream');
 x.upload.onprogress=e=>{p.value=e.loaded/e.total;b.textContent=Math.round(p.value*100)+'%'};
 x.onloadend=()=>{const ok=x.status===204;p.hidden=true;b.textContent=ok?'Sent ✓':x.status===507?'Not enough disk space':'Couldn’t send it';busy=false;upload()};x.send(a)}
$('send').onclick=async()=>{const t=$('text').value;if(!t.trim())return;const r=await fetch('/text',{method:'POST',body:t});if(r.ok)$('text').value='';$('send').textContent=r.ok?'Sent ✓':'Couldn’t send it';setTimeout(()=>$('send').textContent='Send text',1800)};
start()</script></html>"""
