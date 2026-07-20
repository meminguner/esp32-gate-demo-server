#!/usr/bin/env python3
"""ESP32 otopark kapisi demo backend'i (tek dosya, sadece stdlib).

  GET  /api/gate/str?mem=&time=   -> "id:acikMi:doluMu"  (body + X-Gate-Data header)
  PUT  /api/open_gate/<id>        -> acikMi = 1 (tek atimlik tetikleyici)
  PUT  /api/gate-fullness/<id>?is_full=0|1
  GET  /api/state                 -> debug JSON
  GET  /                          -> test paneli

Calistirma:  python3 server.py         (varsayilan port 8090)
             PORT=9090 python3 server.py
"""

import json
import os
import re
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("PORT", 8090))
HOST = "0.0.0.0"

# Tetikleyici darbesi. acikMi kalici durum degil, tek atimlik sinyal.
#
# PULSE_MS = 0  (varsayilan)  -> acikMi=1'i SADECE ilk okuyan alir, hemen 0'a duser.
# PULSE_MS > 0                -> gercek backend gibi, ilk okumadan N ms sonra 0'a duser.
#
# Neden varsayilan 0: firmware'de POLL_INTERVAL_MS=2000, GATE_PULSE_MS=3000.
# ESP32 3. sn'de LED'i sondurup kapiAc() kilidini birakiyor. Sunucu 4 sn boyunca
# 1 dondurseydi, 3-4 sn arasina denk gelen poll kapiyi ikinci kez tetiklerdi.
# 0 modunda bir "Kapiyi Ac" = kesinlikle bir LED yanmasi.
PULSE_MS = int(os.environ.get("PULSE_MS", 0))

_lock = threading.RLock()

GATES = {
    1: {"id": 1, "name": "Kapalı Otopark", "acikMi": 0, "doluMu": 0},
}

_timers = {}          # gate_id -> threading.Timer
STATS = {"pollCount": 0, "lastPoll": None, "events": []}


def gate_string():
    return ";".join(f"{g['id']}:{g['acikMi']}:{g['doluMu']}" for g in GATES.values())


def log(line):
    ts = datetime.now().strftime("%H:%M:%S.") + f"{datetime.now().microsecond // 1000:03d}"
    print(f"[{ts}] {line}", flush=True)
    with _lock:
        STATS["events"].insert(0, {"at": datetime.now().timestamp() * 1000, "line": line})
        del STATS["events"][40:]


def _auto_close(gate_id):
    with _lock:
        GATES[gate_id]["acikMi"] = 0
        _timers.pop(gate_id, None)
        log(f"AUTO      kapı {gate_id} acikMi -> 0   | gate string: {gate_string()}")


def arm_auto_close():
    """ESP32 tetikleyiciyi okuduktan sonra darbeyi sonlandir."""
    with _lock:
        for gid, g in GATES.items():
            if g["acikMi"] != 1 or gid in _timers:
                continue
            if PULSE_MS <= 0:
                # Tek atim: tetikleyiciyi ilk okuyan aldi, hemen dusur.
                g["acikMi"] = 0
                log(f"  ^ tetikleyici ESP32 tarafindan alindi -> kapı {gid} acikMi -> 0   | gate string: {gate_string()}")
            else:
                log(f"  ^ tetikleyici ESP32 tarafindan okundu -> kapı {gid} icin {PULSE_MS} ms sonra acikMi=0")
                t = threading.Timer(PULSE_MS / 1000.0, _auto_close, args=(gid,))
                t.daemon = True
                _timers[gid] = t
                t.start()


CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, PUT, POST, OPTIONS",
    "Access-Control-Allow-Headers": "*",
    "Access-Control-Expose-Headers": "X-Gate-Data",
}

RE_OPEN = re.compile(r"^/api/open_gate/(\d+)$")
RE_FULL = re.compile(r"^/api/gate-fullness/(\d+)$")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "GateDemo/1.0"

    # varsayilan gurultulu access logu kapat, kendi logumuzu basiyoruz
    def log_message(self, fmt, *args):
        pass

    # --- yardimcilar ---
    def _send(self, code, body: bytes, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in {**CORS, **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False, indent=2).encode(),
                   "application/json; charset=utf-8")

    def _ip(self):
        # cloudflared tunelin arkasindayken gercek istemci CF-Connecting-IP'de gelir
        return (self.headers.get("CF-Connecting-IP")
                or (self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or None)
                or self.client_address[0])

    # --- metodlar ---
    def do_OPTIONS(self):
        self.send_response(204)
        for k, v in CORS.items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        q = parse_qs(u.query)

        # --- ESP32'nin sorguladigi endpoint ---
        if path == "/api/gate/str":
            mem = q.get("mem", [None])[0]
            tim = q.get("time", [None])[0]
            with _lock:
                body = gate_string()
                STATS["pollCount"] += 1
                STATS["lastPoll"] = {
                    "at": datetime.now().timestamp() * 1000,
                    "ip": self._ip(), "mem": mem, "time": tim, "returned": body,
                }

            self._send(200, body.encode(), "text/html", {"X-Gate-Data": body})
            log(f"ESP32     GET /api/gate/str  ip={self._ip()}  mem={mem or '-'}  time={tim or '-'}  -> {body}")

            # Yaniti yolladiktan SONRA sayaci baslat: ESP32 stringi almis oluyor.
            arm_auto_close()
            return

        if path == "/api/state":
            with _lock:
                last = dict(STATS["lastPoll"]) if STATS["lastPoll"] else None
                if last:
                    last["sinceMs"] = datetime.now().timestamp() * 1000 - last["at"]
                return self._json(200, {
                    "gates": list(GATES.values()),
                    "gateString": gate_string(),
                    "pulseMs": PULSE_MS,
                    "pollCount": STATS["pollCount"],
                    "lastPoll": last,
                    "events": STATS["events"][:25],
                    "serverTime": datetime.now().timestamp() * 1000,
                })

        if path == "/":
            return self._send(200, PANEL_HTML.encode(), "text/html; charset=utf-8")

        log(f"404       GET {self.path}")
        self._json(404, {"error": "bulunamadı", "path": path})

    def do_PUT(self):
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        q = parse_qs(u.query)

        # istemci body yolladiysa oku, yoksa baglanti bozulur
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)

        m = RE_OPEN.match(path)
        if m:
            gid = int(m.group(1))
            with _lock:
                g = GATES.get(gid)
                if not g:
                    return self._json(404, {"error": f"kapı {gid} yok"})
                # Bekleyen sayac varsa sifirla; darbe bastan baslasin.
                t = _timers.pop(gid, None)
                if t:
                    t.cancel()
                g["acikMi"] = 1
                gs = gate_string()
            log(f"KOMUT     PUT /api/open_gate/{gid}  acikMi -> 1   | gate string: {gs}  (ESP32 okuyunca {PULSE_MS} ms sayac baslar)")
            return self._json(200, {"ok": True, "gate": g, "gateString": gs})

        m = RE_FULL.match(path)
        if m:
            gid = int(m.group(1))
            raw = q.get("is_full", [None])[0]
            if raw not in ("0", "1"):
                return self._json(400, {"error": "is_full=0 veya is_full=1 gerekli"})
            with _lock:
                g = GATES.get(gid)
                if not g:
                    return self._json(404, {"error": f"kapı {gid} yok"})
                g["doluMu"] = int(raw)
                gs = gate_string()
            log(f"KOMUT     PUT /api/gate-fullness/{gid}?is_full={raw}  doluMu -> {g['doluMu']}   | gate string: {gs}")
            return self._json(200, {"ok": True, "gate": g, "gateString": gs})

        log(f"404       PUT {self.path}")
        self._json(404, {"error": "bulunamadı", "path": path})

    do_POST = do_PUT  # kolaylik: PUT yerine POST de kabul


PANEL_HTML = r"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ESP32 Kapı Demo</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; padding:24px; font:15px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;
         background:#0f1115; color:#d8dee9; }
  .wrap { max-width:820px; margin:0 auto; }
  h1 { font-size:18px; margin:0 0 4px; }
  .sub { color:#6b7280; font-size:13px; margin-bottom:20px; }
  .card { background:#171a21; border:1px solid #262b36; border-radius:10px; padding:18px; margin-bottom:14px; }
  .gs { font-size:38px; font-weight:700; letter-spacing:2px; margin:6px 0 2px; }
  .gs .on { color:#4ade80; } .gs .off { color:#4b5563; } .gs .full { color:#f87171; }
  .row { display:flex; gap:26px; flex-wrap:wrap; margin-top:12px; }
  .kv { font-size:13px; } .kv b { display:block; color:#6b7280; font-weight:400; font-size:11px;
        text-transform:uppercase; letter-spacing:.6px; }
  button { font:inherit; font-weight:600; padding:11px 18px; border-radius:8px; border:1px solid #2f3542;
           background:#232833; color:#d8dee9; cursor:pointer; }
  button:hover { background:#2c323f; }
  button.primary { background:#166534; border-color:#166534; color:#dcfce7; }
  button.primary:hover { background:#15803d; }
  button:disabled { opacity:.5; cursor:default; }
  .pulse { display:inline-block; width:9px; height:9px; border-radius:50%; background:#4b5563; margin-right:7px; }
  .pulse.live { background:#4ade80; animation:p 1s ease-out; }
  @keyframes p { from { box-shadow:0 0 0 0 rgba(74,222,128,.7);} to { box-shadow:0 0 0 12px rgba(74,222,128,0);} }
  pre { margin:0; font-size:12px; line-height:1.7; color:#9aa4b2; max-height:280px; overflow:auto;
        white-space:pre-wrap; word-break:break-word; }
  .lbl { color:#6b7280; font-size:11px; text-transform:uppercase; letter-spacing:.6px; margin-bottom:8px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>ESP32 Kapı Demo Sunucusu</h1>
  <div class="sub">GET /api/gate/str &nbsp;·&nbsp; panel 1 sn'de bir yenilenir</div>

  <div class="card">
    <div class="lbl">gate string</div>
    <div class="gs" id="gs">-</div>
    <div class="row">
      <div class="kv"><b>kapı</b><span id="name">-</span></div>
      <div class="kv"><b>açılsın mı</b><span id="acik">-</span></div>
      <div class="kv"><b>dolu mu</b><span id="dolu">-</span></div>
    </div>
  </div>

  <div class="card">
    <div class="lbl"><span class="pulse" id="dot"></span>esp32 son sorgu</div>
    <div class="row">
      <div class="kv"><b>ne zaman</b><span id="since">henüz sorgu yok</span></div>
      <div class="kv"><b>ip</b><span id="ip">-</span></div>
      <div class="kv"><b>mem</b><span id="mem">-</span></div>
      <div class="kv"><b>time</b><span id="time">-</span></div>
      <div class="kv"><b>dönen</b><span id="ret">-</span></div>
      <div class="kv"><b>toplam</b><span id="cnt">0</span></div>
    </div>
  </div>

  <div class="card">
    <div class="row">
      <button class="primary" id="open">Kapıyı Aç</button>
      <button id="toggle">Dolu / Boş</button>
    </div>
  </div>

  <div class="card">
    <div class="lbl">olay akışı</div>
    <pre id="log">-</pre>
  </div>
</div>
<script>
const $ = (id) => document.getElementById(id);
let lastPollAt = 0, doluMu = 0;

async function tick() {
  let s;
  try { s = await (await fetch('/api/state', { cache: 'no-store' })).json(); }
  catch { $('gs').textContent = 'bağlantı yok'; return; }

  const g = s.gates[0];
  doluMu = g.doluMu;
  $('gs').innerHTML = s.gateString.replace(/(\d+):(\d+):(\d+)/g, (_, id, a, d) =>
    id + ':<span class="' + (a === '1' ? 'on' : 'off') + '">' + a + '</span>:' +
         '<span class="' + (d === '1' ? 'full' : 'off') + '">' + d + '</span>');
  $('name').textContent = g.name + ' (id ' + g.id + ')';
  $('acik').textContent = g.acikMi === 1 ? 'EVET — tetiklendi' : 'hayır';
  $('dolu').textContent = g.doluMu === 1 ? 'DOLU' : 'boş';
  $('cnt').textContent = s.pollCount;

  if (s.lastPoll) {
    $('since').textContent = (s.lastPoll.sinceMs / 1000).toFixed(1) + ' sn önce';
    $('ip').textContent = s.lastPoll.ip;
    $('mem').textContent = s.lastPoll.mem ?? '-';
    $('time').textContent = s.lastPoll.time ?? '-';
    $('ret').textContent = s.lastPoll.returned;
    if (s.lastPoll.at !== lastPollAt) {
      lastPollAt = s.lastPoll.at;
      const d = $('dot'); d.classList.remove('live'); void d.offsetWidth; d.classList.add('live');
    }
  }

  $('log').textContent = s.events.map(e =>
    new Date(e.at).toLocaleTimeString('tr-TR') + '  ' + e.line).join('\n') || '-';
}

$('open').onclick = async (e) => {
  e.target.disabled = true;
  await fetch('/api/open_gate/1', { method: 'PUT' });
  await tick();
  setTimeout(() => { e.target.disabled = false; }, 400);
};
$('toggle').onclick = async () => {
  await fetch('/api/gate-fullness/1?is_full=' + (doluMu ? 0 : 1), { method: 'PUT' });
  await tick();
};

tick();
setInterval(tick, 1000);
</script>
</body>
</html>"""


if __name__ == "__main__":
    bar = "─" * 72
    print(bar)
    print(f"  ESP32 kapı demo sunucusu   http://{HOST}:{PORT}")
    print(f"  Test paneli                http://localhost:{PORT}/")
    print(f"  ESP32 endpoint             GET /api/gate/str?mem=<byte>&time=<0-59>")
    print(f"  Başlangıç gate string      {gate_string()}")
    print(f"  Tetikleyici darbe süresi   {PULSE_MS} ms (ESP32 okuduktan sonra)")
    print(bar, flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
