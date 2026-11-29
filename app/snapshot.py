"""Snapshot-Abruf (HTTP) als Alternative/Ergaenzung zum FTP-Upload.

Modus 'ftp': nichts wird geholt, Kameras laden per FTP hoch.
Modus 'snapshot': dieser Worker holt periodisch ein Bild (JPEG, PNG oder WebP) von einer URL
(z. B. Reolink cgi-bin/api.cgi?cmd=Snap) und legt es als JPEG in /data/input ab.
Quellen: 'reolink' (URL aus Host/Kanal), 'custom' (fertige URL) oder 'curl'
(eine eingefuegte curl-/wget-Zeile; sie wird nur ausgewertet, nie ausgefuehrt)
oder 'ftp' (der Worker verbindet sich aktiv per FTP/FTPS zu einem anderen Server und holt dort das Bild).
Die Weiterverarbeitung uebernimmt unveraendert der camera_worker.

Start als Worker: python -m app.snapshot
"""

import base64
import ftplib
import io
import json
import logging
import os
import random
import re
import shlex
import ssl
import string
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import Request, urlopen

from app import db
from app.ftp_source import PROTOS as FTP_PROTOS, fetch_ftp

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
INPUT_DIR = DATA_DIR / "input"
LOGS_DIR = DATA_DIR / "logs"
CONFIG_DIR = DATA_DIR / "config"
STATUS_FILE = CONFIG_DIR / "snapshot_status.json"
TMP_FILE = CONFIG_DIR / "snapshot.tmp"

SETTING_KEY = "snapshot_config"
MASK = "********"
MIN_BYTES = 5000
MAX_BYTES = 15 * 1024 * 1024
KEEP_SNAPS = 3

TARGETS = {
    "tennis": "Tennis -> input/tennis/webcam.jpg",
    "padel_00": "Padel 00 -> input/padel/JJJJ/MM/TT/Padel_00_snap_*.jpg",
    "padel_01": "Padel 01 -> input/padel/JJJJ/MM/TT/Padel_01_snap_*.jpg",
}

SOURCES = ("reolink", "custom", "curl", "ftp")

DEFAULTS = {
    "mode": "ftp",
    "source": "reolink",
    "host": "",
    "port": "",
    "https": False,
    "channel": 0,
    "user": "",
    "password": "",
    "url": "",
    "command": "",
    "ftp_proto": "ftp",
    "ftp_host": "",
    "ftp_port": "",
    "ftp_user": "",
    "ftp_password": "",
    "ftp_path": "",
    "ftp_passive": True,
    "ftp_verify_tls": False,
    "verify_tls": False,
    "interval": 60,
    "timeout": 15,
    "target": "tennis",
}

LOGS_DIR.mkdir(parents=True, exist_ok=True)
logger = logging.getLogger("tpcg-snapshot")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    _fh = RotatingFileHandler(LOGS_DIR / "snapshot.log", maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
    _fh.setFormatter(_fmt)
    logger.addHandler(_fh)
    _sh = logging.StreamHandler(sys.stdout)
    _sh.setFormatter(_fmt)
    logger.addHandler(_sh)


# ----------------- Konfiguration -----------------

def load_config():
    cfg = dict(DEFAULTS)
    raw = db.get_setting(SETTING_KEY)
    if raw:
        try:
            cfg.update(json.loads(raw))
        except ValueError:
            pass
    return cfg


def public_config(cfg):
    out = dict(cfg)
    out["password"] = MASK if cfg.get("password") else ""
    out["command"] = mask_command(cfg.get("command", ""))
    out["ftp_password"] = MASK if cfg.get("ftp_password") else ""
    return out


def save_config(cfg, actor=None):
    # Direkt speichern (nicht ueber db.set_setting), damit Passwoerter nicht im Audit-Log landen
    with db._connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (SETTING_KEY, json.dumps(cfg), db._now()),
        )
    db.add_audit(
        "snapshot_config",
        {"mode": cfg["mode"], "source": cfg["source"], "target": cfg["target"], "interval": cfg["interval"]},
        actor,
    )


def _int(value, name, lo, hi):
    try:
        n = int(str(value).strip())
    except ValueError:
        raise ValueError(f"{name} ist keine Zahl")
    if n < lo or n > hi:
        raise ValueError(f"{name} muss zwischen {lo} und {hi} liegen")
    return n


# ----------------- curl/wget-Befehl -----------------

CMD_MAX_LEN = 4000
_CURL_FLAGS = {"-s", "-S", "-sS", "-Ss", "-f", "-L", "-k", "-q", "-v", "-i", "-I0", "--silent", "--show-error",
               "--fail", "--location", "--insecure", "--compressed", "--no-progress-meter"}
_CURL_ARGS = {"-o", "-O", "-m", "-A", "-u", "-H", "--output", "--max-time", "--connect-timeout", "--retry",
              "--user-agent", "--user", "--header", "--url"}
_WGET_FLAGS = {"-q", "-nv", "-N", "-c", "--quiet", "--no-verbose", "--no-check-certificate", "--no-cache",
               "--no-http-keep-alive", "--content-disposition", "--auth-no-challenge"}
_WGET_ARGS = {"-O", "-T", "-U", "-t", "--output-document", "--timeout", "--tries", "--user-agent", "--user",
              "--password", "--http-user", "--http-password", "--header", "--referer"}


def _split_command(cmd):
    cmd = (cmd or "").replace("\\\r\n", " ").replace("\\\n", " ").strip()
    if not cmd:
        raise ValueError("Kein curl/wget-Befehl angegeben")
    if len(cmd) > CMD_MAX_LEN:
        raise ValueError("Befehl zu lang")
    try:
        tokens = shlex.split(cmd)
    except ValueError as e:
        raise ValueError(f"Befehl nicht lesbar: {e}")
    if not tokens:
        raise ValueError("Kein curl/wget-Befehl angegeben")
    return tokens


def parse_command(cmd):
    """Liest URL, Header, Login und TLS-Option aus einer curl-/wget-Zeile.

    Der Befehl wird NIE ausgefuehrt, nur zerlegt. Unbekannte Optionen werden abgelehnt.
    """
    tokens = _split_command(cmd)
    tool = None
    if os.path.basename(tokens[0]) in ("curl", "wget"):
        tool = os.path.basename(tokens.pop(0))
    flags, args = (_CURL_FLAGS, _CURL_ARGS) if tool == "curl" else (
        (_WGET_FLAGS, _WGET_ARGS) if tool == "wget" else (_CURL_FLAGS | _WGET_FLAGS, _CURL_ARGS | _WGET_ARGS))

    out = {"tool": tool or "url", "url": "", "headers": {}, "user": "", "password": "", "insecure": False,
           "timeout": None}
    i = 0
    while i < len(tokens):
        t = tokens[i]
        i += 1
        if t.startswith("-") and len(t) > 1:
            name, val = (t.split("=", 1) + [None])[:2] if t.startswith("--") else (t, None)
            if name in flags and val is None:
                if name in ("-k", "--insecure", "--no-check-certificate"):
                    out["insecure"] = True
                continue
            if name in args:
                if val is None:
                    if i >= len(tokens):
                        raise ValueError(f"Option {name} braucht einen Wert")
                    val = tokens[i]
                    i += 1
                if name in ("-H", "--header"):
                    if ":" not in val:
                        raise ValueError("Header muss die Form 'Name: Wert' haben")
                    hk, hv = val.split(":", 1)
                    out["headers"][hk.strip()] = hv.strip()
                elif name == "-u" or (name == "--user" and tool != "wget"):
                    u, _, p = val.partition(":")
                    out["user"] = u
                    out["password"] = p
                elif name in ("--user", "--http-user"):
                    out["user"] = val
                elif name in ("--password", "--http-password"):
                    out["password"] = val
                elif name in ("-A", "-U", "--user-agent"):
                    out["headers"]["User-Agent"] = val
                elif name == "--referer":
                    out["headers"]["Referer"] = val
                elif name in ("-m", "--max-time", "-T", "--timeout"):
                    try:
                        out["timeout"] = max(1, min(120, int(float(val))))
                    except ValueError:
                        raise ValueError(f"{name}: Zahl erwartet")
                elif name == "--url":
                    out["url"] = val
                continue
            raise ValueError(f"Option '{name}' wird nicht unterstuetzt")
        if out["url"]:
            raise ValueError(f"Unerwartetes Argument: {t[:40]}")
        out["url"] = t

    if not re.match(r"^https?://", out["url"] or ""):
        raise ValueError("Im Befehl fehlt eine http(s)://-URL")
    sp = urlsplit(out["url"])
    if sp.username and not out["user"]:
        out["user"] = unquote(sp.username)
        out["password"] = unquote(sp.password or "")
    return out


def mask_command(cmd):
    """Maskiert Passwoerter im Befehl fuer die Anzeige."""
    if not cmd:
        return ""
    try:
        tokens = shlex.split(cmd.replace("\\\n", " "))
    except ValueError:
        return MASK
    res = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        res.append(t)
        i += 1
        if t in ("-u", "--user") and i < len(tokens) and ":" in tokens[i]:
            res.append(tokens[i].split(":", 1)[0] + ":" + MASK)
            i += 1
        elif t in ("--password", "--http-password") and i < len(tokens):
            res.append(MASK)
            i += 1
        elif t.startswith(("--password=", "--http-password=")):
            res[-1] = t.split("=", 1)[0] + "=" + MASK
        elif t.startswith(("--user=", "--http-user=")) and ":" in t:
            res[-1] = t.split(":", 1)[0] + ":" + MASK
        elif re.match(r"^https?://[^/@\s]+:[^/@\s]*@", t):
            res[-1] = re.sub(r"^(https?://[^/@:\s]+):[^/@\s]*@", r"\1:" + MASK + "@", t)
    return shlex.join(res)


def detect_image(data):
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def to_jpeg(data):
    from PIL import Image
    with Image.open(io.BytesIO(data)) as img:
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        return buf.getvalue()


def sanitize(body, old):
    cfg = dict(old)
    mode = body.get("mode", cfg["mode"])
    if mode not in ("ftp", "snapshot"):
        raise ValueError("Modus ungueltig")
    source = body.get("source", cfg["source"])
    if source not in SOURCES:
        raise ValueError("Quelle ungueltig")
    target = body.get("target", cfg["target"])
    if target not in TARGETS:
        raise ValueError("Ziel ungueltig")

    host = str(body.get("host", cfg["host"])).strip()
    host = re.sub(r"^https?://", "", host).strip("/")
    if host and not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host):
        raise ValueError("Host ungueltig")

    port = str(body.get("port", cfg["port"])).strip()
    if port:
        port = str(_int(port, "Port", 1, 65535))

    url = str(body.get("url", cfg["url"])).strip()
    if url and not re.match(r"^https?://", url):
        raise ValueError("URL muss mit http:// oder https:// beginnen")

    command = str(body.get("command", cfg.get("command", ""))).strip()
    if MASK in command:
        # Maskierte Anzeige zurueckgeschickt: gespeicherten Befehl behalten
        command = cfg.get("command", "")
    if command:
        parse_command(command)

    pw = body.get("password")
    if pw not in (None, "", MASK):
        cfg["password"] = str(pw)

    ftp_proto = body.get("ftp_proto", cfg.get("ftp_proto", "ftp"))
    if ftp_proto not in FTP_PROTOS:
        raise ValueError("FTP-Protokoll ungueltig")
    ftp_host = str(body.get("ftp_host", cfg.get("ftp_host", ""))).strip()
    ftp_host = re.sub(r"^(ftps?|sftp)://", "", ftp_host).strip("/")
    if ftp_host and not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", ftp_host):
        raise ValueError("FTP-Host ungueltig")
    ftp_port = str(body.get("ftp_port", cfg.get("ftp_port", ""))).strip()
    if ftp_port:
        ftp_port = str(_int(ftp_port, "FTP-Port", 1, 65535))
    ftp_path = str(body.get("ftp_path", cfg.get("ftp_path", ""))).strip()
    if ftp_path and (re.search(r"[\x00-\x1f]", ftp_path) or ".." in ftp_path.split("/")):
        raise ValueError("FTP-Pfad ungueltig")
    ftp_user = str(body.get("ftp_user", cfg.get("ftp_user", ""))).strip()
    if re.search(r"[\x00-\x1f]", ftp_user):
        raise ValueError("FTP-Benutzer ungueltig")
    fpw = body.get("ftp_password")
    if fpw not in (None, "", MASK):
        if re.search(r"[\x00-\x1f]", str(fpw)):
            raise ValueError("FTP-Passwort ungueltig")
        cfg["ftp_password"] = str(fpw)

    cfg.update({
        "mode": mode,
        "source": source,
        "target": target,
        "host": host,
        "port": port,
        "url": url,
        "command": command,
        "ftp_proto": ftp_proto,
        "ftp_host": ftp_host,
        "ftp_port": ftp_port,
        "ftp_path": ftp_path,
        "ftp_user": ftp_user,
        "ftp_passive": bool(body.get("ftp_passive", cfg.get("ftp_passive", True))),
        "ftp_verify_tls": bool(body.get("ftp_verify_tls", cfg.get("ftp_verify_tls", False))),
        "user": str(body.get("user", cfg["user"])).strip(),
        "https": bool(body.get("https", cfg["https"])),
        "verify_tls": bool(body.get("verify_tls", cfg["verify_tls"])),
        "channel": _int(body.get("channel", cfg["channel"]), "Kanal", 0, 15),
        "interval": _int(body.get("interval", cfg["interval"]), "Intervall", 10, 3600),
    })

    if mode == "snapshot":
        if source == "reolink" and not cfg["host"]:
            raise ValueError("Fuer den Snapshot-Modus fehlt der Host")
        if source == "custom" and not cfg["url"]:
            raise ValueError("Fuer den Snapshot-Modus fehlt die URL")
        if source == "curl" and not cfg["command"]:
            raise ValueError("Fuer den Snapshot-Modus fehlt der curl-/wget-Befehl")
        if source == "ftp" and not cfg["ftp_host"]:
            raise ValueError("Fuer den Snapshot-Modus fehlt der FTP-Host")
        if source == "ftp" and not cfg["ftp_path"]:
            raise ValueError("Fuer den Snapshot-Modus fehlt der FTP-Pfad (Datei, oder Verzeichnis mit / am Ende)")
    return cfg


# ----------------- Abruf -----------------

def build_url(cfg):
    if cfg["source"] == "curl":
        return parse_command(cfg.get("command", ""))["url"]
    if cfg["source"] == "custom":
        if not cfg["url"]:
            raise ValueError("Keine URL konfiguriert")
        return cfg["url"]
    if not cfg["host"]:
        raise ValueError("Kein Host konfiguriert")
    scheme = "https" if cfg["https"] else "http"
    hostport = cfg["host"] + (":" + str(cfg["port"]) if cfg["port"] else "")
    rs = "".join(random.choices(string.ascii_lowercase + string.digits, k=10))
    return (
        f"{scheme}://{hostport}/cgi-bin/api.cgi?cmd=Snap&channel={int(cfg['channel'])}&rs={rs}"
        f"&user={quote(cfg['user'], safe='')}&password={quote(cfg['password'], safe='')}"
    )


def _safe_host(url):
    try:
        return urlsplit(url).netloc.split("@")[-1]
    except Exception:
        return "?"


def target_path(target):
    now = datetime.now()
    if target == "tennis":
        return INPUT_DIR / "tennis" / "webcam.jpg", None
    prefix = "Padel_00" if target == "padel_00" else "Padel_01"
    day_dir = INPUT_DIR / "padel" / now.strftime("%Y/%m/%d")
    return day_dir / f"{prefix}_snap_{now.strftime('%H%M%S')}.jpg", prefix


def _result(ok, message, **extra):
    res = {"ok": ok, "message": message, "ts": datetime.now().isoformat(timespec="seconds")}
    res.update(extra)
    return res


def _fetch_http(cfg):
    """HTTP-Abruf (reolink, custom, curl). Rueckgabe: (data, content_type, host)."""
    timeout = int(cfg.get("timeout", 15))
    verify = bool(cfg.get("verify_tls"))
    headers = {"User-Agent": "hAI-TPCG-Snapshot/1.0", "Accept": "image/jpeg,image/png,image/webp,*/*"}
    if cfg["source"] == "curl":
        cmd = parse_command(cfg.get("command", ""))
        url = cmd["url"]
        headers.update(cmd["headers"])
        if cmd["user"]:
            token = base64.b64encode(f"{cmd['user']}:{cmd['password']}".encode()).decode()
            headers["Authorization"] = "Basic " + token
            # Zugangsdaten nicht in der URL mitschicken
            sp = urlsplit(url)
            if sp.username:
                url = sp._replace(netloc=sp.netloc.split("@")[-1]).geturl()
        verify = not cmd["insecure"]
        if cmd["timeout"]:
            timeout = cmd["timeout"]
    else:
        url = build_url(cfg)
        if cfg["source"] == "custom" and cfg.get("user"):
            token = base64.b64encode(f"{cfg['user']}:{cfg.get('password', '')}".encode()).decode()
            headers["Authorization"] = "Basic " + token

    ctx = None
    if url.startswith("https"):
        ctx = ssl.create_default_context() if verify else ssl._create_unverified_context()
    host = _safe_host(url)
    try:
        with urlopen(Request(url, headers=headers), timeout=timeout, context=ctx) as r:
            return r.read(MAX_BYTES + 1), r.headers.get("Content-Type", ""), host
    except HTTPError as e:
        raise IOError(f"{host}: HTTP {e.code}")
    except URLError as e:
        raise IOError(f"{host}: Verbindungsfehler ({e.reason})")
    except Exception as e:
        raise IOError(f"{host}: {e!r}")


def fetch_once(cfg, save=True):
    t0 = time.time()
    try:
        if cfg["source"] == "ftp":
            host = cfg.get("ftp_host") or "?"
            try:
                data, fname = fetch_ftp(cfg, MAX_BYTES)
            except ftplib.all_errors as e:
                return _result(False, f"{host}: FTP-Fehler ({e})")
            ctype = "ftp:" + fname
        else:
            data, ctype, host = _fetch_http(cfg)
    except (ValueError, IOError) as e:
        return _result(False, str(e))

    ms = int((time.time() - t0) * 1000)
    if len(data) > MAX_BYTES:
        return _result(False, f"{host}: Antwort groesser als {MAX_BYTES} Bytes")
    fmt = detect_image(data)
    if not fmt:
        snippet = re.sub(r"[^\x20-\x7e]", "", data[:120].decode("latin-1"))
        return _result(False, f"{host}: kein JPEG/PNG/WebP (Content-Type '{ctype}', Anfang: {snippet})")
    if len(data) < MIN_BYTES:
        return _result(False, f"{host}: Bild zu klein ({len(data)} Bytes)")

    if fmt != "jpeg":
        try:
            data = to_jpeg(data)
        except Exception as e:
            return _result(False, f"{host}: Umwandlung {fmt} -> JPEG fehlgeschlagen ({e!r})")

    if not save:
        return _result(True, f"{host}: {fmt.upper()} ok, {len(data)} Bytes in {ms} ms (Test, nicht gespeichert)", bytes=len(data))

    dest, prefix = target_path(cfg["target"])
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        TMP_FILE.write_bytes(data)
        os.replace(TMP_FILE, dest)
        if prefix:
            snaps = sorted(dest.parent.glob(f"{prefix}_snap_*.jpg"))
            for old in snaps[:-KEEP_SNAPS]:
                old.unlink(missing_ok=True)
    except Exception as e:
        return _result(False, f"Speichern fehlgeschlagen: {e!r}")

    rel = str(dest.relative_to(DATA_DIR))
    note = "" if fmt == "jpeg" else f" ({fmt.upper()} -> JPEG)"
    return _result(True, f"{host}: {len(data)} Bytes in {ms} ms{note} -> {rel}", bytes=len(data), file=rel)


# ----------------- Status -----------------

def read_status():
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_status(res):
    st = read_status()
    st["last_run"] = res["ts"]
    st["ok"] = res["ok"]
    st["message"] = res["message"]
    st["bytes"] = res.get("bytes", 0)
    if res["ok"]:
        st["last_success"] = res["ts"]
        st["file"] = res.get("file", "")
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps(st), encoding="utf-8")


# ----------------- Flask-Routen -----------------

def register(app, require_auth, get_actor):
    from flask import jsonify, request

    @app.get("/api/snapshot")
    @require_auth
    def api_snapshot_get():
        return jsonify({"config": public_config(load_config()), "status": read_status(), "targets": TARGETS})

    @app.post("/api/snapshot")
    @require_auth
    def api_snapshot_save():
        body = request.get_json(silent=True) or {}
        try:
            cfg = sanitize(body, load_config())
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        save_config(cfg, get_actor())
        logger.info("Konfiguration gespeichert: Modus=%s Quelle=%s Ziel=%s Intervall=%ss",
                    cfg["mode"], cfg["source"], cfg["target"], cfg["interval"])
        return jsonify({"status": "saved", "config": public_config(cfg)})

    @app.post("/api/snapshot/test")
    @require_auth
    def api_snapshot_test():
        body = request.get_json(silent=True) or {}
        try:
            cfg = sanitize(body, load_config())
        except ValueError as e:
            return jsonify({"ok": False, "message": str(e)}), 400
        return jsonify(fetch_once(cfg, save=False))


# ----------------- Worker-Schleife -----------------

def run_loop():
    logger.info("Snapshot-Worker gestartet")
    last_run = 0.0
    last_ok = None
    last_log = 0.0
    while True:
        try:
            cfg = load_config()
            if cfg["mode"] == "snapshot":
                if time.time() - last_run >= max(10, int(cfg["interval"])):
                    last_run = time.time()
                    res = fetch_once(cfg, save=True)
                    write_status(res)
                    now = time.time()
                    if res["ok"] != last_ok or now - last_log >= 600:
                        if res["ok"]:
                            logger.info("Snapshot OK: %s", res["message"])
                        else:
                            logger.warning("Snapshot FEHLER: %s", res["message"])
                        last_ok = res["ok"]
                        last_log = now
            else:
                last_run = 0.0
                last_ok = None
        except Exception:
            logger.exception("Fehler im Snapshot-Worker")
        time.sleep(2)


if __name__ == "__main__":
    run_loop()
