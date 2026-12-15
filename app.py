import io
import json
import os
import secrets
import socket
import struct
import threading
import time
import urllib.request
import zipfile
from datetime import datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from flask import (
    Flask,
    jsonify,
    render_template,
    request,
    send_file,
    send_from_directory,
)

from werkzeug.utils import secure_filename

from ascii_converter import (
    DEFAULT_OPTIONS,
    delete_ascii,
    load_ascii,
    load_playlist,
    normalize_options,
    preview_ascii_frame,
    rebuild_cache,
    save_ascii,
)

from performance.monitor import (
    get_all_stats,
)


# ============================================================
# APP
# ============================================================

app = Flask(__name__)


# ============================================================
# CONFIGURATION
# ============================================================

MEDIA_FOLDER = "media"
ASCII_FOLDER = "ascii"
SETTINGS_FOLDER = "settings"

LAYOUT_FILE = os.path.join(
    SETTINGS_FOLDER,
    "_display_layout.json",
)

SCREEN_FILE = os.path.join(
    SETTINGS_FOLDER,
    "_display_screen.json",
)

PRESETS_FILE = os.path.join(
    SETTINGS_FOLDER,
    "_display_presets.json",
)

TOGGLES_FILE = os.path.join(
    SETTINGS_FOLDER,
    "_performance_toggles.json",
)

DEVICES_FILE = os.path.join(
    "performance",
    "devices.json",
)

AGENT_OFFLINE_TIMEOUT = 30
DISCOVERY_PORT = 5001

ALLOWED_EXTENSIONS = {
    "png",
    "jpg",
    "jpeg",
    "webp",
    "bmp",
    "gif",
}


# ============================================================
# STATE
# ============================================================

conversions = {}
_cached_tz_name = None


# ============================================================
# DIRECTORIES
# ============================================================

os.makedirs(
    MEDIA_FOLDER,
    exist_ok=True,
)

os.makedirs(
    ASCII_FOLDER,
    exist_ok=True,
)

os.makedirs(
    SETTINGS_FOLDER,
    exist_ok=True,
)

os.makedirs(
    os.path.dirname(DEVICES_FILE),
    exist_ok=True,
)


# ============================================================
# FILE HELPERS
# ============================================================

def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(
            ".",
            1,
        )[1].lower()
        in ALLOWED_EXTENSIONS
    )


def unique_filename(
    folder,
    filename,
):
    name, extension = os.path.splitext(
        filename
    )

    counter = 1
    new_name = filename

    while os.path.exists(
        os.path.join(
            folder,
            new_name,
        )
    ):
        counter += 1

        new_name = (
            f"{name}{counter}{extension}"
        )

    return new_name


def find_media_file(name):
    for filename in os.listdir(MEDIA_FOLDER):
        base_name, _ = os.path.splitext(filename)
        if base_name == name:
            return os.path.join(MEDIA_FOLDER, filename)
    return None


# ============================================================
# INTERNET TIME HELPERS (IN MEMORY ONLY, NEVER SAVED TO DISK)
# ============================================================

def _fetch_ntp_unix():
    ntp_delta = 2208988800  # 1900-01-01 to 1970-01-01
    packet = b"\x1b" + 47 * b"\0"
    for host in ("time.cloudflare.com", "time.google.com", "pool.ntp.org"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(1.5)
            sock.sendto(packet, (host, 123))
            data, _ = sock.recvfrom(1024)
            if len(data) >= 48:
                secs, frac = struct.unpack("!II", data[40:48])
                return (secs - ntp_delta) + (frac / (2 ** 32)), f"ntp:{host}"
        except Exception:
            continue
        finally:
            sock.close()
    return None, None


def _fetch_http_unix():
    for url in ("https://cloudflare.com", "https://www.google.com"):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                date_hdr = resp.headers.get("Date")
                if date_hdr:
                    dt = parsedate_to_datetime(date_hdr)
                    return dt.timestamp(), f"http:{url}"
        except Exception:
            continue
    return None, None


def _get_internet_timezone_name():
    global _cached_tz_name
    if _cached_tz_name:
        return _cached_tz_name

    try:
        with urllib.request.urlopen("https://ipwho.is/", timeout=2.0) as resp:
            info = json.loads(resp.read().decode("utf-8", errors="ignore"))
            tz_obj = info.get("timezone") or {}
            tz_id = tz_obj.get("id")
            if tz_id:
                ZoneInfo(tz_id)
                _cached_tz_name = tz_id
                return _cached_tz_name
    except Exception:
        pass

    try:
        with urllib.request.urlopen("https://ipapi.co/timezone/", timeout=2.0) as resp:
            tz_id = resp.read().decode("utf-8", errors="ignore").strip()
            if tz_id:
                ZoneInfo(tz_id)
                _cached_tz_name = tz_id
                return _cached_tz_name
    except Exception:
        pass

    return None


# ============================================================
# ASCII CONVERSION
# ============================================================

def background_convert(path, options=None):
    filename = os.path.basename(path)

    name = os.path.splitext(
        filename
    )[0]

    conversions[name] = {
        "status": "processing"
    }

    try:
        print(
            f"Starting conversion: {path}"
        )

        save_ascii(
            path,
            ASCII_FOLDER,
            options=options,
        )

        rebuild_cache(
            MEDIA_FOLDER,
            ASCII_FOLDER,
        )

        conversions[name] = {
            "status": "ready"
        }

        print(
            f"Finished conversion: {path}"
        )

    except Exception as error:
        conversions[name] = {
            "status": "error",
            "message": str(error),
        }

        print(
            f"Conversion error: {error}"
        )


def start_conversion(path, options=None):
    thread = threading.Thread(
        target=background_convert,
        args=(path, options),
        daemon=True,
    )

    thread.start()


# ============================================================
# SETTINGS & PRESETS
# ============================================================

def load_item_settings(name):
    path = os.path.join(SETTINGS_FOLDER, name + ".json")
    data = {"fps": 10, "display_time": 5, "custom": False}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as file:
                saved = json.load(file)
                data.update(saved)
                data["custom"] = True
        except Exception:
            pass
    return data


def save_settings(
    name,
    fps=None,
    display_time=None,
    ascii_options=None,
):
    data = load_item_settings(name)
    data.pop("custom", None)

    if fps is not None:
        data["fps"] = int(fps)
    if display_time is not None:
        data["display_time"] = int(display_time)
    if ascii_options is not None:
        data["ascii_options"] = normalize_options(ascii_options)

    path = os.path.join(
        SETTINGS_FOLDER,
        name + ".json",
    )

    with open(
        path,
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            data,
            file,
            indent=4,
        )


def load_presets_file():
    if not os.path.exists(PRESETS_FILE):
        return {}
    try:
        with open(PRESETS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_presets_file(presets):
    with open(PRESETS_FILE, "w", encoding="utf-8") as f:
        json.dump(presets, f, indent=4)


def load_toggles_file():
    if not os.path.exists(TOGGLES_FILE):
        return {}
    try:
        with open(TOGGLES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_toggles_file(toggles):
    with open(TOGGLES_FILE, "w", encoding="utf-8") as f:
        json.dump(toggles, f, indent=4)


# ============================================================
# DEVICE FILE
# ============================================================

def load_device_file():
    if not os.path.exists(
        DEVICES_FILE
    ):
        return []

    try:
        with open(
            DEVICES_FILE,
            "r",
        ) as file:
            data = json.load(file)

        if isinstance(
            data,
            list,
        ):
            return data

    except Exception as error:
        print(
            "DEVICE FILE ERROR:",
            error,
        )

    return []


def save_device_file(devices):
    with open(
        DEVICES_FILE,
        "w",
    ) as file:
        json.dump(
            devices,
            file,
            indent=4,
        )


def generate_agent_token():
    return secrets.token_urlsafe(
        48
    )


def get_client_ip():
    forwarded = request.headers.get(
        "X-Forwarded-For"
    )

    if forwarded:
        return forwarded.split(
            ","
        )[0].strip()

    return request.remote_addr or "N/A"


def get_server_ip_for(peer_ip):
    sock = socket.socket(
        socket.AF_INET,
        socket.SOCK_DGRAM,
    )
    try:
        sock.settimeout(0.2)
        sock.connect((peer_ip, 5000))
        return sock.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        sock.close()


# ============================================================
# AGENT / LAN DISCOVERY SERVER
# ============================================================

def agent_discovery_server():
    sock = socket.socket(
        socket.AF_INET,
        socket.SOCK_DGRAM,
    )

    sock.setsockopt(
        socket.SOL_SOCKET,
        socket.SO_REUSEADDR,
        1,
    )
    sock.setsockopt(
        socket.SOL_SOCKET,
        socket.SO_BROADCAST,
        1,
    )

    try:
        sock.bind(
            (
                "0.0.0.0",
                DISCOVERY_PORT,
            )
        )

    except Exception as error:
        print(
            "Agent discovery failed:",
            error,
        )

        return

    print(
        "Agent discovery listening on "
        f"UDP {DISCOVERY_PORT}"
    )

    hostname = socket.gethostname()

    while True:
        try:
            data, address = sock.recvfrom(
                1024
            )

            message = data.decode(
                errors="ignore"
            ).strip()

            if (
                message
                != "DISPLAYSERVER_DISCOVER"
            ):
                continue

            server_ip = get_server_ip_for(address[0])
            response = json.dumps(
                {
                    "server_ip": server_ip,
                    "port": 5000,
                    "hostname": hostname,
                    "url": f"http://{server_ip}:5000",
                    "mdns_url": f"http://{hostname}.local:5000",
                    "display_url": f"http://{server_ip}:5000/display",
                }
            ).encode()

            sock.sendto(
                response,
                address,
            )

            print(
                "Discovery request from:",
                address[0],
            )

        except Exception as error:
            print(
                "Discovery error:",
                error,
            )


# ============================================================
# PAGES
# ============================================================

@app.route("/")
def index():
    return render_template(
        "index.html"
    )


@app.route("/display")
def display():
    return render_template(
        "display.html"
    )


@app.route("/gallery")
def gallery():
    return render_template(
        "gallery.html"
    )


@app.route("/upload")
def upload_page():
    return render_template(
        "upload.html"
    )


@app.route("/performance")
def performance():
    return render_template(
        "performance.html"
    )


@app.route("/settings")
def settings_page():
    return render_template(
        "settings.html"
    )


# ============================================================
# INTERNET TIME API (FETCHES FRESH EACH CALL, NEVER SAVED)
# ============================================================

@app.route("/api/time")
def api_time():
    unix_ts, source = _fetch_ntp_unix()
    if unix_ts is None:
        unix_ts, source = _fetch_http_unix()

    if unix_ts is None:
        return jsonify({"ok": False, "error": "Internet time unavailable"}), 503

    tz_name = _get_internet_timezone_name()
    if tz_name:
        dt = datetime.fromtimestamp(unix_ts, tz=ZoneInfo(tz_name))
    else:
        dt = datetime.fromtimestamp(unix_ts).astimezone()
        tz_name = str(dt.tzinfo)

    offset = dt.utcoffset()
    offset_min = int(offset.total_seconds() // 60) if offset else 0

    return jsonify(
        {
            "ok": True,
            "unix_ms": int(unix_ts * 1000),
            "tz_offset_min": offset_min,
            "tz_name": tz_name,
            "source": source,
        }
    )


# ============================================================
# SCREEN, LAYOUT, PRESETS, TOGGLES & EXPORT/IMPORT API
# ============================================================

def _default_layout(sw, sh):
    return {
        "customized": False,
        "screen": {"width": sw, "height": sh},
        "widgets": {
            "gif": {"x": round(sw * 0.35), "y": round(sh * 0.12), "fontSize": 10, "lineHeight": 10, "zIndex": 1, "visible": True},
            "performance": {"x": 20, "y": 20, "fontSize": 14, "lineHeight": 18, "zIndex": 5, "visible": True},
            "clock": {
                "x": max(20, sw - 290),
                "y": max(20, sh - 105),
                "fontSize": 11,
                "lineHeight": 12,
                "zIndex": 10,
                "visible": True,
                "style": "classic",
                "color": "white",
                "use24h": True,
            },
        },
        "media": {},
    }


@app.route("/api/screen", methods=["POST"])
def update_screen():
    data = request.get_json(silent=True) or {}
    try:
        w = max(320, int(data.get("width", 1366)))
        h = max(240, int(data.get("height", 768)))
    except (TypeError, ValueError):
        return jsonify({"status": "error"}), 400

    with open(SCREEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"width": w, "height": h}, f, indent=4)

    return jsonify({"status": "ok", "width": w, "height": h})


@app.route("/api/layout", methods=["GET", "POST"])
def api_layout():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        if "widgets" not in data or "screen" not in data:
            return jsonify({"status": "error", "message": "Invalid layout"}), 400

        data.setdefault("media", {})
        with open(LAYOUT_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)

        return jsonify({"status": "saved"})

    screen = {"width": 1366, "height": 768}
    screen_detected = False
    if os.path.exists(SCREEN_FILE):
        try:
            with open(SCREEN_FILE, "r", encoding="utf-8") as f:
                screen = json.load(f)
                screen_detected = True
        except Exception:
            pass

    sw = int(screen.get("width", 1366))
    sh = int(screen.get("height", 768))

    if os.path.exists(LAYOUT_FILE):
        try:
            with open(LAYOUT_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                saved["customized"] = True
                saved.setdefault("media", {})
                clk = saved.get("widgets", {}).get("clock", {})
                clk.setdefault("style", "classic")
                clk.setdefault("color", "white")
                clk.setdefault("use24h", True)
                if screen_detected:
                    saved["screen"] = screen
                saved["screen_detected"] = screen_detected
                return jsonify(saved)
        except Exception:
            pass

    defaults = _default_layout(sw, sh)
    defaults["screen_detected"] = screen_detected
    return jsonify(defaults)


@app.route("/api/toggles", methods=["GET", "POST"])
def api_toggles():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        toggles = load_toggles_file()
        for k, v in data.items():
            toggles[str(k)] = bool(v)
        save_toggles_file(toggles)
        return jsonify({"status": "saved", "toggles": toggles})

    return jsonify(load_toggles_file())


@app.route("/api/presets", methods=["GET", "POST"])
def api_presets():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        layout_data = data.get("layout")
        if not name or not isinstance(layout_data, dict):
            return jsonify({"status": "error", "message": "Invalid preset name or layout"}), 400

        presets = load_presets_file()
        presets[name] = layout_data
        save_presets_file(presets)
        return jsonify({"status": "saved", "name": name})

    return jsonify({"presets": load_presets_file()})


@app.route("/api/presets/<name>", methods=["DELETE"])
def delete_preset(name):
    presets = load_presets_file()
    if name in presets:
        del presets[name]
        save_presets_file(presets)
        return jsonify({"status": "deleted"})
    return jsonify({"status": "not_found"}), 404


@app.route("/api/export", methods=["GET"])
def api_export():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder in (MEDIA_FOLDER, ASCII_FOLDER, SETTINGS_FOLDER):
            if not os.path.isdir(folder):
                continue
            for filename in sorted(os.listdir(folder)):
                full_path = os.path.join(folder, filename)
                if os.path.isfile(full_path):
                    zf.write(full_path, arcname=f"{folder}/{filename}")

    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/zip",
        as_attachment=True,
        download_name="displayserver-presets-and-gifs.zip",
    )


@app.route("/api/import", methods=["POST"])
def api_import():
    if "file" not in request.files:
        return jsonify({"status": "error", "message": "No zip file provided"}), 400

    upload_file = request.files["file"]
    if not upload_file.filename:
        return jsonify({"status": "error", "message": "Empty filename"}), 400

    restored = 0
    try:
        with zipfile.ZipFile(upload_file.stream, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                rel = member.filename.replace("\\", "/").lstrip("/")
                if ".." in rel.split("/"):
                    continue

                parts = rel.split("/", 1)
                if len(parts) != 2:
                    continue
                folder, filename = parts[0], os.path.basename(parts[1])
                if folder not in (MEDIA_FOLDER, ASCII_FOLDER, SETTINGS_FOLDER) or not filename:
                    continue

                if folder == SETTINGS_FOLDER and filename == os.path.basename(SCREEN_FILE):
                    continue

                dest_path = os.path.join(folder, filename)
                with zf.open(member, "r") as src, open(dest_path, "wb") as dst:
                    dst.write(src.read())
                restored += 1
    except zipfile.BadZipFile:
        return jsonify({"status": "error", "message": "Invalid ZIP file"}), 400
    except Exception as error:
        return jsonify({"status": "error", "message": str(error)}), 500

    rebuild_cache(MEDIA_FOLDER, ASCII_FOLDER)
    return jsonify({"status": "ok", "restored_files": restored})


# ============================================================
# LIVE ASCII ADJUSTER & RE-RENDER API
# ============================================================

@app.route("/api/ascii_options/<name>")
def api_ascii_options(name):
    item_settings = load_item_settings(name)
    opts = item_settings.get("ascii_options")
    if not opts:
        ascii_data = load_ascii(name, ASCII_FOLDER)
        if ascii_data and isinstance(ascii_data.get("options"), dict):
            opts = ascii_data["options"]
    return jsonify(normalize_options(opts or DEFAULT_OPTIONS))


@app.route("/api/ascii_preview/<name>", methods=["POST"])
def api_ascii_preview(name):
    media_path = find_media_file(name)
    if not media_path:
        return jsonify({"ok": False, "error": "Media file not found"}), 404

    data = request.get_json(silent=True) or {}
    try:
        preview = preview_ascii_frame(media_path, options=data)
        return jsonify({"ok": True, **preview})
    except Exception as error:
        return jsonify({"ok": False, "error": str(error)}), 500


@app.route("/api/rerender/<name>", methods=["POST"])
def api_rerender(name):
    media_path = find_media_file(name)
    if not media_path:
        return jsonify({"status": "error", "message": "Media file not found"}), 404

    data = request.get_json(silent=True) or {}
    opts = normalize_options(data)
    save_settings(name, ascii_options=opts)
    start_conversion(media_path, options=opts)

    return jsonify({"status": "processing", "options": opts})


# ============================================================
# GALLERY API
# ============================================================

@app.route("/api/gallery")
def api_gallery():
    return jsonify(
        sorted(os.listdir(MEDIA_FOLDER))
    )


# ============================================================
# DEVICE API
# ============================================================

@app.route(
    "/api/devices",
    methods=["GET"],
)
def get_devices():
    try:
        devices = load_device_file()

        public_devices = []

        for device in devices:
            item = dict(device)
            item.pop("agent_token", None)
            item.pop("stats", None)
            public_devices.append(item)

        return jsonify(
            public_devices
        )

    except Exception as error:
        print(
            "LOAD DEVICES ERROR:",
            error,
        )

        return jsonify(
            {
                "message":
                    str(error)
            }
        ), 500


@app.route(
    "/api/devices/<name>",
    methods=["DELETE"],
)
def delete_device(name):
    devices = load_device_file()

    original_count = len(
        devices
    )

    devices = [
        device
        for device in devices
        if device.get("name")
        != name
    ]

    save_device_file(
        devices
    )

    deleted = (
        len(devices)
        < original_count
    )

    print(
        f"DEVICE DELETE: {name} -> "
        f"{'deleted' if deleted else 'not found'}"
    )

    return jsonify(
        {
            "status":
                "deleted"
                if deleted
                else "not_found"
        }
    )


# ============================================================
# AGENT REGISTRATION
# ============================================================

@app.route(
    "/api/agent/register",
    methods=["POST"],
)
def agent_register():
    data = request.get_json(
        silent=True
    )

    if not data:
        return jsonify(
            {
                "status": "error",
                "message":
                    "Invalid JSON",
            }
        ), 400

    name = data.get(
        "name"
    )

    hostname = data.get(
        "hostname",
        name,
    )

    os_type = data.get(
        "os",
        "windows",
    )

    agent_id = data.get(
        "agent_id",
        name,
    )

    if not name:
        return jsonify(
            {
                "status": "error",
                "message":
                    "Missing agent name",
            }
        ), 400

    devices = load_device_file()

    client_ip = get_client_ip()

    for device in devices:
        if (
            device.get("agent_id")
            == agent_id
        ):
            device["ip"] = client_ip

            save_device_file(
                devices
            )

            return jsonify(
                {
                    "status":
                        "registered",

                    "token":
                        device.get(
                            "agent_token"
                        ),

                    "name":
                        device.get(
                            "name"
                        ),
                }
            )

    token = (
        generate_agent_token()
    )

    device = {
        "name": name,
        "type": "agent",
        "os": os_type,
        "hostname": hostname,
        "ip": client_ip,
        "agent_id": agent_id,
        "agent_token": token,
        "status": "offline",
        "last_seen": 0,
        "stats": {},
    }

    devices = [
        existing
        for existing in devices
        if existing.get("name")
        != name
    ]

    devices.append(
        device
    )

    save_device_file(
        devices
    )

    print(
        f"AGENT REGISTERED: {name} from {client_ip}"
    )

    return jsonify(
        {
            "status":
                "registered",

            "token":
                token,

            "name":
                name,
        }
    )


# ============================================================
# AGENT REPORT
# ============================================================

@app.route(
    "/api/agent/report",
    methods=["POST"],
)
def agent_report():
    data = request.get_json(
        silent=True
    )

    if not data:
        return jsonify(
            {
                "status": "error",
                "message":
                    "Invalid JSON",
            }
        ), 400

    token = data.get(
        "token"
    )

    if not token:
        return jsonify(
            {
                "status": "error",
                "message":
                    "Missing token",
            }
        ), 401

    devices = load_device_file()

    target = None

    for device in devices:
        if (
            device.get("agent_token")
            == token
        ):
            target = device
            break

    if target is None:
        return jsonify(
            {
                "status": "error",
                "message":
                    "Invalid agent token",
            }
        ), 401

    target["ip"] = get_client_ip()

    target["stats"] = data.get(
        "stats",
        {},
    )

    target["status"] = "online"

    target["last_seen"] = (
        time.time()
    )

    if data.get("hostname"):
        target["hostname"] = (
            data["hostname"]
        )

    save_device_file(
        devices
    )

    return jsonify(
        {
            "status": "ok"
        }
    )


# ============================================================
# AGENT HEARTBEAT
# ============================================================

@app.route(
    "/api/agent/heartbeat",
    methods=["POST"],
)
def agent_heartbeat():
    data = request.get_json(
        silent=True
    )

    if not data:
        return jsonify(
            {
                "status":
                    "error"
            }
        ), 400

    token = data.get(
        "token"
    )

    if not token:
        return jsonify(
            {
                "status":
                    "error"
            }
        ), 401

    devices = load_device_file()

    for device in devices:
        if (
            device.get("agent_token")
            == token
        ):
            device["ip"] = get_client_ip()

            device["status"] = (
                "online"
            )

            device["last_seen"] = (
                time.time()
            )

            save_device_file(
                devices
            )

            return jsonify(
                {
                    "status":
                        "ok"
                }
            )

    return jsonify(
        {
            "status":
                "invalid token"
        }
    ), 401


# ============================================================
# PERFORMANCE API
# ============================================================

@app.route(
    "/api/performance"
)
def api_performance():
    result = {}

    local_name = None
    try:
        local_stats = get_all_stats()
        local_name = local_stats.get("hostname") or socket.gethostname()
        result[local_name] = local_stats
    except Exception as error:
        print(
            "LOCAL STATS ERROR:",
            error,
        )

    devices = load_device_file()

    now = time.time()

    for device in devices:

        name = device.get(
            "name"
        )

        if not name or name == local_name:
            continue

        last_seen = device.get(
            "last_seen",
            0,
        )

        online = (
            now - last_seen
            <= AGENT_OFFLINE_TIMEOUT
        )

        if online:

            stats = dict(
                device.get(
                    "stats",
                    {},
                )
            )

            result[name] = {
                **stats,

                "status":
                    "online",

                "os":
                    device.get(
                        "os",
                        "unknown",
                    ),

                "ip":
                    device.get(
                        "ip",
                        "N/A",
                    ),
            }

        else:

            result[name] = {
                "status":
                    "offline",

                "os":
                    device.get(
                        "os",
                        "unknown",
                    ),

                "ip":
                    device.get(
                        "ip",
                        "N/A",
                    ),

                "cpu":
                    "OFFLINE",

                "cpu_temp":
                    "OFFLINE",

                "cpu_power":
                    "OFFLINE",

                "cpu_model":
                    "OFFLINE",

                "system_power":
                    "OFFLINE",

                "ram":
                    "OFFLINE",

                "gpus":
                    [],

                "hostname":
                    device.get(
                        "hostname",
                        name,
                    ),
            }

    return jsonify(
        result
    )


# ============================================================
# PLAYLIST & VERSIONS
# ============================================================

@app.route(
    "/api/playlist"
)
def api_playlist():
    return jsonify(
        load_playlist(
            ASCII_FOLDER
        )
    )


@app.route(
    "/api/playlist_versions"
)
def api_playlist_versions():
    playlist = load_playlist(ASCII_FOLDER)
    versions = {}
    for name in playlist:
        p = os.path.join(ASCII_FOLDER, name + ".json")
        try:
            versions[name] = os.path.getmtime(p)
        except OSError:
            versions[name] = 0
    return jsonify(versions)


# ============================================================
# CONVERSION STATUS
# ============================================================

@app.route(
    "/api/status/<name>"
)
def conversion_status(name):
    return jsonify(
        conversions.get(
            name,
            {
                "status":
                    "unknown"
            },
        )
    )


# ============================================================
# ASCII MEDIA API
# ============================================================

@app.route(
    "/api/media/<name>"
)
def api_media(name):
    data = load_ascii(
        name,
        ASCII_FOLDER,
    )

    if data is None:
        return jsonify(
            {
                "error":
                    "not ready"
            }
        ), 404

    return jsonify(
        data
    )


# ============================================================
# SETTINGS
# ============================================================

@app.route(
    "/api/settings/<name>",
    methods=["POST"],
)
def update_settings(name):
    data = request.get_json(
        silent=True
    ) or {}

    try:
        fps = int(
            data.get(
                "fps",
                10,
            )
        )

        display_time = int(
            data.get(
                "display_time",
                5,
            )
        )

    except (
        TypeError,
        ValueError,
    ):
        return jsonify(
            {
                "message":
                    "Invalid settings"
            }
        ), 400

    save_settings(
        name,
        fps=fps,
        display_time=display_time,
    )

    return jsonify(
        {
            "status":
                "saved"
        }
    )


@app.route(
    "/api/settings/<name>"
)
def get_settings(name):
    return jsonify(load_item_settings(name))


# ============================================================
# UPLOAD
# ============================================================

@app.route(
    "/api/upload",
    methods=["POST"],
)
def upload():
    if "files" not in request.files:
        return jsonify(
            {
                "error":
                    "no files"
            }
        ), 400

    files = request.files.getlist(
        "files"
    )

    uploaded = []

    for file in files:

        if not file.filename:
            continue

        if not allowed_file(
            file.filename
        ):
            continue

        filename = secure_filename(
            file.filename
        )

        filename = unique_filename(
            MEDIA_FOLDER,
            filename,
        )

        path = os.path.join(
            MEDIA_FOLDER,
            filename,
        )

        file.save(
            path
        )

        start_conversion(
            path
        )

        uploaded.append(
            filename
        )

    return jsonify(
        {
            "status":
                "uploaded",

            "files":
                uploaded,

            "message":
                "Conversions started",
        }
    )


# ============================================================
# DELETE MEDIA
# ============================================================

@app.route(
    "/api/delete/<name>",
    methods=["DELETE"],
)
def delete(name):
    for filename in os.listdir(
        MEDIA_FOLDER
    ):

        base_name, extension = (
            os.path.splitext(
                filename
            )
        )

        if base_name == name:

            path = os.path.join(
                MEDIA_FOLDER,
                filename,
            )

            try:
                os.remove(path)
            except FileNotFoundError:
                pass

            break

    delete_ascii(
        name,
        ASCII_FOLDER,
    )

    conversions.pop(
        name,
        None,
    )

    return jsonify(
        {
            "status":
                "deleted"
        }
    )


# ============================================================
# MEDIA
# ============================================================

@app.route(
    "/media/<filename>"
)
def media(filename):
    return send_from_directory(
        MEDIA_FOLDER,
        filename,
    )


# ============================================================
# START SERVER
# ============================================================

if __name__ == "__main__":

    print()
    print(
        "================================"
    )
    print(
        " DISPLAYSERVER"
    )
    print(
        "================================"
    )
    print()

    discovery_thread = threading.Thread(
        target=agent_discovery_server,
        daemon=True,
    )

    discovery_thread.start()

    print(
        "DisplayServer running on "
        "http://0.0.0.0:5000"
    )

    print(
        "Agent discovery running on "
        "UDP 5001"
    )

    print()

    app.run(
        host="0.0.0.0",
        port=5000,
    )