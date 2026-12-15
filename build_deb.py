import io
import os
import re
import tarfile
import time

APP_NAME = "displayserver"
VERSION = "1.0.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DEB = os.path.join(BASE_DIR, f"{APP_NAME}_{VERSION}_all.deb")
NOW = int(time.time())


def find_file(name):
    # Templates must ALWAYS be picked from templates/ first!
    if name.endswith(".html"):
        search_dirs = ["templates", ""]
    elif name.endswith(".py") and name == "monitor.py":
        search_dirs = ["performance", ""]
    else:
        search_dirs = ["", "templates", "performance"]

    for rel_dir in search_dirs:
        path = os.path.join(BASE_DIR, rel_dir, name) if rel_dir else os.path.join(BASE_DIR, name)
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(f"Missing required file: {name}")


def read_lf(path):
    with open(path, "rb") as f:
        return f.read().replace(b"\r\n", b"\n")


def add_dir(tf, arcname):
    ti = tarfile.TarInfo(name=arcname)
    ti.type = tarfile.DIRTYPE
    ti.mode = 0o755
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = NOW
    tf.addfile(ti)


def add_file(tf, arcname, data, mode=0o644):
    ti = tarfile.TarInfo(name=arcname)
    ti.type = tarfile.REGTYPE
    ti.mode = mode
    ti.size = len(data)
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = NOW
    tf.addfile(ti, io.BytesIO(data))


def ar_member(name, payload):
    header = (
        f"{name:<16}"
        f"{NOW:<12}"
        f"{0:<6}"
        f"{0:<6}"
        f"{100644:<8}"
        f"{len(payload):<10}"
        "`\n"
    ).encode("ascii")
    assert len(header) == 60
    out = header + payload
    if len(payload) % 2 == 1:
        out += b"\n"
    return out


def main():
    print("Collecting files for debian package:")

    app_path = find_file("app.py")
    conv_path = find_file("ascii_converter.py")
    mon_path = find_file("monitor.py")
    idx_path = find_file("index.html")
    dsp_path = find_file("display.html")
    gal_path = find_file("gallery.html")
    upl_path = find_file("upload.html")
    prf_path = find_file("performance.html")
    set_path = find_file("settings.html")

    all_files = [
        ("app.py", app_path),
        ("ascii_converter.py", conv_path),
        ("monitor.py", mon_path),
        ("index.html", idx_path),
        ("display.html", dsp_path),
        ("gallery.html", gal_path),
        ("upload.html", upl_path),
        ("performance.html", prf_path),
        ("settings.html", set_path),
    ]

    for name, path in all_files:
        info = ""
        if name.endswith(".html"):
            content = read_lf(path).decode("utf-8", errors="ignore")
            m = re.search(r"<title>(.*?)</title>", content, re.IGNORECASE)
            title = m.group(1) if m else "No <title>"
            info = f" -> Title: '{title}'"
        print(f"  [+] {name:<18} from: {os.path.relpath(path, BASE_DIR)}{info}")

    app_raw = read_lf(app_path)
    if b"_os.chdir" not in b"\n".join(app_raw.splitlines()[:5]):
        header = (
            b"#!/usr/bin/env python3\n"
            b"import os as _os\n"
            b"_os.chdir(_os.path.dirname(_os.path.realpath(__file__)))\n"
        )
        app_raw = header + app_raw

    conv_raw = read_lf(conv_path)
    mon_raw = read_lf(mon_path)
    idx_raw = read_lf(idx_path)
    dsp_raw = read_lf(dsp_path)
    gal_raw = read_lf(gal_path)
    upl_raw = read_lf(upl_path)
    prf_raw = read_lf(prf_path)
    set_raw = read_lf(set_path)

    css_path = os.path.join(BASE_DIR, "static", "style.css")
    css_raw = read_lf(css_path) if os.path.isfile(css_path) else b""

    launcher_sh = (
        "#!/bin/sh\n"
        'cd /opt/displayserver && exec /usr/bin/python3 /opt/displayserver/app.py "$@"\n'
    ).encode("utf-8")

    kiosk_sh = (
        "#!/bin/sh\n"
        "xset s off\n"
        "xset -dpms\n"
        "xset s noblank\n"
        "unclutter -idle 0.5 -root &\n"
        "openbox &\n\n"
        "i=0\n"
        'while [ "$i" -lt 20 ]; do\n'
        '    python3 -c "import urllib.request; urllib.request.urlopen(\'http://127.0.0.1:5000/display\')" 2>/dev/null && break\n'
        "    sleep 0.5\n"
        "    i=$((i + 1))\n"
        "done\n\n"
        "exec chromium \\\n"
        "  --kiosk \\\n"
        "  --no-sandbox \\\n"
        "  --no-first-run \\\n"
        "  --disable-restore-session-state \\\n"
        "  --user-data-dir=/var/lib/displayserver/chromium-kiosk \\\n"
        "  --noerrdialogs \\\n"
        "  --disable-infobars \\\n"
        "  --disable-session-crashed-bubble \\\n"
        "  --autoplay-policy=no-user-gesture-required \\\n"
        "  http://127.0.0.1:5000/display\n"
    ).encode("utf-8")

    profile_sh = (
        'if [ -t 0 ] && [ -z "${DISPLAY:-}" ] && [ "$(tty 2>/dev/null)" = "/dev/tty1" ]; then\n'
        "    startx /opt/displayserver/kiosk.sh\n"
        "fi\n"
    ).encode("utf-8")

    service_unit = (
        "[Unit]\n"
        "Description=DisplayServer ASCII & Performance Monitor\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        "WorkingDirectory=/opt/displayserver\n"
        "ExecStart=/usr/local/bin/displayserver\n"
        "Restart=always\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    ).encode("utf-8")

    avahi_service = (
        '<?xml version="1.0" standalone="no"?>\n'
        '<!DOCTYPE service-group SYSTEM "avahi-service.dtd">\n'
        "<service-group>\n"
        '  <name replace-wildcards="yes">DisplayServer on %h</name>\n'
        "  <service>\n"
        "    <type>_http._tcp</type>\n"
        "    <port>5000</port>\n"
        "  </service>\n"
        "</service-group>\n"
    ).encode("utf-8")

    data_files = [
        ("./opt/displayserver/app.py", app_raw, 0o755),
        ("./opt/displayserver/ascii_converter.py", conv_raw, 0o644),
        ("./opt/displayserver/kiosk.sh", kiosk_sh, 0o755),
        ("./opt/displayserver/performance/__init__.py", b"", 0o644),
        ("./opt/displayserver/performance/monitor.py", mon_raw, 0o644),
        ("./opt/displayserver/static/style.css", css_raw, 0o644),
        ("./opt/displayserver/templates/index.html", idx_raw, 0o644),
        ("./opt/displayserver/templates/display.html", dsp_raw, 0o644),
        ("./opt/displayserver/templates/gallery.html", gal_raw, 0o644),
        ("./opt/displayserver/templates/upload.html", upl_raw, 0o644),
        ("./opt/displayserver/templates/performance.html", prf_raw, 0o644),
        ("./opt/displayserver/templates/settings.html", set_raw, 0o644),
        ("./etc/avahi/services/displayserver.service", avahi_service, 0o644),
        ("./etc/profile.d/displayserver-kiosk.sh", profile_sh, 0o644),
        ("./lib/systemd/system/displayserver.service", service_unit, 0o644),
        ("./usr/local/bin/displayserver", launcher_sh, 0o755),
    ]

    data_dirs = [
        ".",
        "./etc",
        "./etc/avahi",
        "./etc/avahi/services",
        "./etc/profile.d",
        "./lib",
        "./lib/systemd",
        "./lib/systemd/system",
        "./opt",
        "./opt/displayserver",
        "./opt/displayserver/ascii",
        "./opt/displayserver/media",
        "./opt/displayserver/performance",
        "./opt/displayserver/settings",
        "./opt/displayserver/static",
        "./opt/displayserver/templates",
        "./usr",
        "./usr/local",
        "./usr/local/bin",
    ]

    data_buf = io.BytesIO()
    with tarfile.open(fileobj=data_buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tf:
        for d in data_dirs:
            add_dir(tf, d)
        for path, content, mode in data_files:
            add_file(tf, path, content, mode)
    data_tgz = data_buf.getvalue()

    installed_kb = max(1, sum(len(c) for _, c, _ in data_files) // 1024)

    control_txt = (
        f"Package: {APP_NAME}\n"
        f"Version: {VERSION}\n"
        "Section: utils\n"
        "Priority: optional\n"
        "Architecture: all\n"
        f"Installed-Size: {installed_kb}\n"
        "Maintainer: local-admin\n"
        "Depends: python3, python3-flask, python3-pil, python3-psutil, xserver-xorg, xinit, x11-xserver-utils, openbox, chromium, unclutter, avahi-daemon\n"
        "Description: Standalone DisplayServer ASCII & Performance Monitor\n"
    ).encode("utf-8")

    postinst = (
        "#!/bin/sh\n"
        "set -e\n"
        "rm -f /root/.xinitrc\n"
        "rm -rf /var/lib/displayserver/chromium-kiosk\n"
        "mkdir -p /var/lib/displayserver/chromium-kiosk\n"
        "modprobe coretemp 2>/dev/null || true\n"
        "python3 -m compileall -q /opt/displayserver || true\n"
        "systemctl daemon-reload || true\n"
        "systemctl enable avahi-daemon || true\n"
        "systemctl restart avahi-daemon || true\n"
        "systemctl enable displayserver.service || true\n"
        "systemctl restart displayserver.service || true\n"
    ).encode("utf-8")

    prerm = (
        "#!/bin/sh\n"
        "set -e\n"
        'if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then\n'
        "    systemctl stop displayserver.service || true\n"
        "    systemctl disable displayserver.service || true\n"
        "fi\n"
    ).encode("utf-8")

    postrm = (
        "#!/bin/sh\n"
        "set -e\n"
        "systemctl daemon-reload || true\n"
        "systemctl restart avahi-daemon 2>/dev/null || true\n"
        'if [ "$1" = "purge" ]; then\n'
        "    rm -rf /opt/displayserver /var/lib/displayserver\n"
        "fi\n"
    ).encode("utf-8")

    ctrl_buf = io.BytesIO()
    with tarfile.open(fileobj=ctrl_buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tf:
        add_dir(tf, ".")
        add_file(tf, "./control", control_txt, 0o644)
        add_file(tf, "./postinst", postinst, 0o755)
        add_file(tf, "./prerm", prerm, 0o755)
        add_file(tf, "./postrm", postrm, 0o755)
    ctrl_tgz = ctrl_buf.getvalue()

    with open(OUT_DEB, "wb") as deb:
        deb.write(b"!<arch>\n")
        deb.write(ar_member("debian-binary", b"2.0\n"))
        deb.write(ar_member("control.tar.gz", ctrl_tgz))
        deb.write(ar_member("data.tar.gz", data_tgz))

    print(f"\nBuilt single installer file: {OUT_DEB}")


if __name__ == "__main__":
    main()