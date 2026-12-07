"""
LAN Drop - transfer file antara Desktop <-> HP lewat 1 jaringan WiFi/LAN yang sama.

Tanpa QR code, tanpa aplikasi tambahan di HP, tanpa modul pihak ketiga.
Cara pakai:
    python app.py
Lalu buka alamat IP / nama komputer yang tampil di browser HP.
Hanya perangkat yang terhubung di jaringan lokal yang sama yang diizinkan mengakses.
"""

import ipaddress
import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- konfigurasi
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FILES_DIR = os.path.join(BASE_DIR, "files")
INDEX_HTML = os.path.join(BASE_DIR, "index.html")
DEFAULT_PORT = int(os.environ.get("PORT", "8000"))
CHUNK = 1024 * 1024  # 1 MB
PART_SUFFIX = ".part"
PEER_TTL = 15  # detik sebelum perangkat dianggap tidak aktif
NET_CACHE_TTL = 5  # cache deteksi adapter jaringan (detik)

os.makedirs(FILES_DIR, exist_ok=True)
_name_lock = threading.Lock()
_peer_lock = threading.Lock()
_net_lock = threading.Lock()
_net_cache = {"ts": 0.0, "data": None}


# ---------------------------------------------------------------- utilitas jaringan
def _run_quiet(cmd):
    kwargs = {"capture_output": True, "text": True, "timeout": 2}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(cmd, **kwargs)
        return res.stdout if res.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def get_primary_ip() -> str:
    """Cari IP lokal utama (WiFi/LAN). Tidak butuh koneksi internet."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def get_wifi_ssid():
    """Ambil nama WiFi (SSID) jika komputer tersambung lewat WiFi."""
    if sys.platform == "win32":
        out = _run_quiet(["netsh", "wlan", "show", "interfaces"])
        connected = re.search(r"^\s*State\s*:\s*connected\b", out, re.MULTILINE | re.IGNORECASE)
        if connected:
            m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.MULTILINE)
            if m:
                ssid = m.group(1).strip()
                if ssid:
                    return ssid
    elif sys.platform == "darwin":
        out = _run_quiet(["networksetup", "-getairportnetwork", "en0"])
        m = re.search(r"Current Wi-Fi Network:\s*(.+)", out)
        if m:
            return m.group(1).strip()
    else:
        out = _run_quiet(["iwgetid", "-r"]).strip()
        if out:
            return out
    return None


def _friendly_adapter_name(raw: str, ip: str) -> str:
    low = raw.lower()
    if ip.startswith("192.168.137."):
        return "Mobile Hotspot"
    if "wi-fi" in low or "wireless" in low or "wlan" in low:
        return "Wi-Fi"
    if "ethernet" in low:
        return "Ethernet / LAN"
    cleaned = re.sub(r"^(Ethernet|Wireless LAN|Unknown)\s+adapter\s+", "", raw, flags=re.IGNORECASE)
    return cleaned.strip(": ") or "Jaringan Lokal"


def _parse_windows_interfaces():
    out = _run_quiet(["ipconfig"])
    if not out:
        return []
    found = []
    adapter = None
    cur_ip = None
    cur_mask = None

    def flush():
        if adapter and cur_ip and not cur_ip.startswith("127."):
            subnet = None
            if cur_mask:
                try:
                    subnet = str(ipaddress.IPv4Network(f"{cur_ip}/{cur_mask}", strict=False))
                except ValueError:
                    pass
            found.append({
                "name": _friendly_adapter_name(adapter, cur_ip),
                "ip": cur_ip,
                "subnet": subnet,
            })

    for line in out.splitlines():
        if line and not line[0].isspace() and line.rstrip().endswith(":"):
            flush()
            adapter = line.rstrip(": ")
            cur_ip = None
            cur_mask = None
            continue
        m_ip = re.search(r"IPv4 Address[^:]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", line)
        if m_ip:
            cur_ip = m_ip.group(1)
            continue
        m_mask = re.search(r"Subnet Mask[^:]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", line)
        if m_mask:
            cur_mask = m_mask.group(1)
    flush()
    return found


def get_network_snapshot(port: int, force: bool = False):
    """Deteksi adapter IPv4 lokal aktif, SSID WiFi, dan alamat URL (di-cache 5 detik)."""
    now = time.time()
    with _net_lock:
        if not force and _net_cache["data"] and (now - _net_cache["ts"]) < NET_CACHE_TTL:
            return _net_cache["data"]

    primary = get_primary_ip()
    interfaces = _parse_windows_interfaces() if sys.platform == "win32" else []

    seen = {item["ip"] for item in interfaces}
    # Pastikan IP utama dan semua IP dari hostname masuk
    candidates = [primary]
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidates.append(info[4][0])
    except OSError:
        pass

    for ip in candidates:
        if ip and not ip.startswith("127.") and ip not in seen:
            interfaces.append({
                "name": "Mobile Hotspot" if ip.startswith("192.168.137.") else "Jaringan Lokal",
                "ip": ip,
                "subnet": None,
            })
            seen.add(ip)

    # Urutkan agar IP utama selalu di paling atas; sembunyikan APIPA (169.254.x.x) jika ada IP asli
    real = [x for x in interfaces if not x["ip"].startswith("169.254.")]
    if real:
        interfaces = real
    interfaces.sort(key=lambda x: (x["ip"] != primary, x["ip"]))
    if not interfaces:
        interfaces = [{"name": "Lokal", "ip": "127.0.0.1", "subnet": "127.0.0.0/8"}]

    for idx, item in enumerate(interfaces):
        item["primary"] = idx == 0 and item["ip"] != "127.0.0.1"
        item["url"] = f"http://{item['ip']}:{port}"

    host = socket.gethostname()
    snapshot = {
        "host": host,
        "port": port,
        "wifi": get_wifi_ssid(),
        "interfaces": interfaces,
        "own_ips": {item["ip"] for item in interfaces} | {"127.0.0.1", "::1"},
        "mdns_url": f"http://{host}.local:{port}" if host else None,
    }
    with _net_lock:
        _net_cache["ts"] = now
        _net_cache["data"] = snapshot
    return snapshot


def is_lan_client(ip: str) -> bool:
    """True jika IP berasal dari jaringan lokal (WiFi/LAN/Hotspot), bukan internet publik."""
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_loopback or addr.is_private or addr.is_link_local


def detect_device_label(ua: str) -> str:
    """Identifikasi jenis perangkat HP/browser dari User-Agent."""
    low = (ua or "").lower()
    if "iphone" in low:
        return "iPhone"
    if "ipad" in low:
        return "iPad"
    if "android" in low:
        m = re.search(r"Android\s+[\d.]+;\s*([^;)]+)", ua or "", re.IGNORECASE)
        if m:
            model = re.sub(r"\s*Build/.*$", "", m.group(1)).strip()
            if model and model.upper() != "K":
                return f"Android ({model[:28]})"
        return "HP Android"
    if "windows" in low:
        return "Komputer Windows"
    if "macintosh" in low or "mac os" in low:
        return "Mac"
    if "linux" in low:
        return "Linux"
    return "Perangkat Lokal"


# ---------------------------------------------------------------- utilitas file
def safe_name(name: str) -> str:
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = "file"
    if name.endswith(PART_SUFFIX):
        name += "_"
    root, ext = os.path.splitext(name)
    return root[:180] + ext[:20]


def reserve_path(name: str) -> str:
    """Cari nama yang belum dipakai: foto.jpg -> foto (1).jpg, dst."""
    root, ext = os.path.splitext(name)
    with _name_lock:
        i = 0
        while True:
            candidate = name if i == 0 else f"{root} ({i}){ext}"
            path = os.path.join(FILES_DIR, candidate)
            if not os.path.exists(path) and not os.path.exists(path + PART_SUFFIX):
                open(path + PART_SUFFIX, "wb").close()  # reservasi
                return path
            i += 1


def resolve_file(name: str):
    """Kembalikan path file di FILES_DIR jika valid (anti path traversal)."""
    if not name or name != os.path.basename(name) or name.endswith(PART_SUFFIX):
        return None
    path = os.path.join(FILES_DIR, name)
    if os.path.commonpath([os.path.realpath(path), os.path.realpath(FILES_DIR)]) != os.path.realpath(FILES_DIR):
        return None
    return path if os.path.isfile(path) else None


def list_files():
    items = []
    with os.scandir(FILES_DIR) as it:
        for e in it:
            if e.is_file() and not e.name.endswith(PART_SUFFIX):
                st = e.stat()
                items.append({"name": e.name, "size": st.st_size, "mtime": st.st_mtime})
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


# ---------------------------------------------------------------- HTTP handler
class Handler(BaseHTTPRequestHandler):
    server_version = "LanDrop/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # diam, kita log manual
        pass

    def log(self, msg):
        print(f"[{time.strftime('%H:%M:%S')}] {self.client_address[0]:<15} {msg}", flush=True)

    # ------------------------------------------------ jaringan & perangkat
    def net(self):
        return get_network_snapshot(self.server.server_port)

    def is_local(self) -> bool:
        """True jika request berasal dari komputer ini sendiri (mode desktop)."""
        ip = self.client_address[0]
        return ip in self.net()["own_ips"]

    def record_peer(self):
        """Catat perangkat lain (HP) yang sedang terhubung di jaringan yang sama."""
        if self.is_local():
            return
        ip = self.client_address[0]
        device = detect_device_label(self.headers.get("User-Agent", ""))
        now = time.time()
        with _peer_lock:
            is_new = ip not in self.server.peers or (now - self.server.peers[ip]["last_seen"]) > PEER_TTL
            self.server.peers[ip] = {"ip": ip, "device": device, "last_seen": now}
        if is_new:
            self.log(f"TERHUBUNG {device}")

    def active_peers(self):
        now = time.time()
        with _peer_lock:
            stale = [ip for ip, p in self.server.peers.items() if (now - p["last_seen"]) > PEER_TTL]
            for ip in stale:
                del self.server.peers[ip]
            return sorted(
                [{"ip": p["ip"], "device": p["device"]} for p in self.server.peers.values()],
                key=lambda x: x["ip"],
            )

    # ------------------------------------------------ helpers
    def send_bytes(self, code, body: bytes, ctype="text/plain; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, code, obj):
        self.send_bytes(code, json.dumps(obj).encode(), "application/json")

    def parse(self):
        u = urllib.parse.urlsplit(self.path)
        return urllib.parse.unquote(u.path), urllib.parse.parse_qs(u.query)

    def guard(self) -> bool:
        if is_lan_client(self.client_address[0]):
            return True
        self.log("DITOLAK (bukan dari jaringan lokal)")
        page = (
            "<html><body style='font-family:sans-serif;text-align:center;padding:40px'>"
            "<h2>Akses ditolak</h2>"
            "<p>Hanya perangkat yang terhubung di jaringan WiFi/LAN yang sama yang bisa mengakses.</p>"
            "</body></html>"
        )
        self.close_connection = True
        self.send_bytes(403, page.encode(), "text/html; charset=utf-8")
        return False

    def drain(self):
        """Buang body request yang tidak dibaca agar koneksi keep-alive tetap sehat."""
        remaining = int(self.headers.get("Content-Length", 0) or 0)
        while remaining > 0:
            chunk = self.rfile.read(min(CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)

    # ------------------------------------------------ routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path, qs = self.parse()
        if path == "/favicon.ico":
            return self.send_bytes(204, b"")
        if not self.guard():
            return

        self.record_peer()

        if path == "/":
            with open(INDEX_HTML, "rb") as f:
                return self.send_bytes(200, f.read(), "text/html; charset=utf-8")

        if path == "/api/files":
            return self.send_json(200, list_files())

        if path == "/api/info":
            snap = self.net()
            local = self.is_local()
            return self.send_json(200, {
                "local": local,
                "host": snap["host"],
                "port": snap["port"],
                "wifi": snap["wifi"],
                "client_ip": self.client_address[0],
                "interfaces": snap["interfaces"] if local else None,
                "mdns_url": snap["mdns_url"] if local else None,
                "folder": FILES_DIR if local else None,
                "peers": self.active_peers() if local else None,
            })

        if path.startswith("/download/"):
            return self.serve_file(path[len("/download/"):], qs)

        self.send_bytes(404, b"Not found")

    def do_POST(self):
        path, _ = self.parse()
        if not self.guard():
            return self.drain()
        self.record_peer()
        if path == "/api/upload":
            return self.handle_upload()
        if path == "/api/open-folder" and self.is_local():
            self.drain()
            try:
                if sys.platform == "win32":
                    os.startfile(FILES_DIR)  # type: ignore[attr-defined]
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", FILES_DIR])
                else:
                    subprocess.Popen(["xdg-open", FILES_DIR])
            except Exception as e:  # noqa: BLE001
                return self.send_json(500, {"error": str(e)})
            return self.send_json(200, {"ok": True})
        self.drain()
        self.send_bytes(404, b"Not found")

    def do_DELETE(self):
        path, _ = self.parse()
        if not self.guard():
            return
        self.record_peer()
        if path.startswith("/api/files/"):
            fp = resolve_file(path[len("/api/files/"):])
            if not fp:
                return self.send_json(404, {"error": "File tidak ditemukan"})
            os.remove(fp)
            self.log(f"HAPUS  {os.path.basename(fp)}")
            return self.send_json(200, {"ok": True})
        self.send_bytes(404, b"Not found")

    # ------------------------------------------------ upload (streaming, hemat RAM)
    def handle_upload(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.send_json(411, {"error": "Content-Length dibutuhkan"})
        name = safe_name(urllib.parse.unquote(self.headers.get("X-Filename", "file")))
        final = reserve_path(name)
        tmp = final + PART_SUFFIX
        remaining = length
        t0 = time.time()
        try:
            with open(tmp, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if remaining:
                raise ConnectionError("Upload terputus")
            os.replace(tmp, final)
        except Exception as e:  # noqa: BLE001
            if os.path.exists(tmp):
                os.remove(tmp)
            self.log(f"GAGAL  upload {name}: {e}")
            self.close_connection = True
            try:
                return self.send_json(400, {"error": str(e)})
            except OSError:
                return
        dt = max(time.time() - t0, 1e-6)
        self.log(f"TERIMA {os.path.basename(final)} ({human(length)}, {human(length / dt)}/s)")
        self.send_json(200, {"ok": True, "name": os.path.basename(final)})

    # ------------------------------------------------ download (mendukung Range / resume)
    def serve_file(self, name, qs):
        fp = resolve_file(name)
        if not fp:
            return self.send_bytes(404, b"File tidak ditemukan")
        size = os.path.getsize(fp)
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        if m and size > 0 and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:  # suffix range: bytes=-500
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206

        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        disp = "inline" if qs.get("inline") else "attachment"
        quoted = urllib.parse.quote(os.path.basename(fp))
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", f"{disp}; filename*=UTF-8''{quoted}")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        if code == 200:
            self.log(f"KIRIM  {os.path.basename(fp)} ({human(size)})")
        remaining = end - start + 1
        try:
            with open(fp, "rb") as f:
                f.seek(start)
                while remaining > 0:
                    chunk = f.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (ConnectionError, OSError):
            self.close_connection = True


# ---------------------------------------------------------------- main
def start_server():
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 20):
        try:
            return ThreadingHTTPServer(("0.0.0.0", port), Handler), port
        except OSError:
            continue
    raise SystemExit("Tidak ada port kosong di rentang %d-%d" % (DEFAULT_PORT, DEFAULT_PORT + 19))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

    httpd, port = start_server()
    httpd.daemon_threads = True
    httpd.peers = {}
    snap = get_network_snapshot(port, force=True)

    print("=" * 62)
    print("  LAN Drop - Transfer File Desktop <-> HP (1 Jaringan Lokal)")
    print("=" * 62)
    if snap["wifi"]:
        print(f"  Wi-Fi       : {snap['wifi']}")
    print("  Buka alamat ini di browser HP:")
    for item in snap["interfaces"]:
        tag = f"  [{item['name']}]"
        print(f"     {item['url']:<28}{tag}")
    if snap["mdns_url"]:
        print(f"     {snap['mdns_url']:<28}  [Nama PC]")
    print(f"  Desktop     : http://localhost:{port}")
    print(f"  Folder file : {FILES_DIR}")
    print("=" * 62)
    print("  HP & komputer harus terhubung ke WiFi/jaringan yang sama.")
    print("  Hanya perangkat di jaringan lokal yang diizinkan mengakses.")
    print("  Tekan Ctrl+C untuk berhenti.\n")

    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://localhost:{port}")).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer dihentikan.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
