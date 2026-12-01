# hAI.TPCGCamScript – Spezifikation (Endstand 2026-12-01)

Repository: https://github.com/jbkunama1/hAI.TPCGCamScript (archiviert)

## Ziel

Containerisierte Bildverarbeitung für TPCG-Live-Kameras:

- Bilder per FTP, FTPS oder SFTP annehmen oder aktiv per HTTP(S) und FTP/FTPS abholen
- Zuschneiden und Verkleinern für die Live-Seite
- Web-Admin mit Basic-Auth, API mit Key-Schutz, Audit-Log, Skript-Editor mit Backup

## Architektur

Basis `debian:bookworm-slim`, ein Container, Python-Umgebung unter `/venv`. `supervisord` startet:

| Programm | Aufruf | Aufgabe |
|----------|--------|---------|
| gunicorn | `app.wsgi:app`, 3 Worker, Port 8080 | Flask: Admin, API, Live-Seite |
| camera_worker | `app/camera_worker.py` | Verarbeitung von `/data/input` nach `/data/output` |
| snapshot_worker | `python -m app.snapshot` | aktiver Bildabruf |
| vsftpd | `/etc/vsftpd.conf` | FTP und explizites FTPS, Port 21 |
| vsftpd-990 | `/etc/vsftpd-990.conf` | implizites FTPS, Port 990 |
| sshd | `sshd -D` | SFTP, Port 22 |

Ports nach außen: 8067 (HTTP), 21, 2222 (SFTP), 9900 (implizites FTPS), 30000-30010 (passive Ports; Port 21 nutzt 30000-30005, Port 990 nutzt 30006-30010). `PASV_ADDRESS` wird beim Start in die vsftpd-Konfiguration geschrieben. Zertifikate: selbstsigniert (ssl-cert-snakeoil). Das Compose-Netzwerk `highfishNetwork` ist extern und muss vorhanden sein. Daten: Host `/opt/hai-tpcg-cam-script/data` nach `/data`.

Anwendungsversion: 1.5.0 (`APP_VERSION`).

## Datenfluss

1. Bilder kommen per Upload (FTP, FTPS, SFTP) oder durch den `snapshot_worker` nach `/data/input`.
2. Der `camera_worker` verarbeitet sie alle `PROCESS_INTERVAL_SECONDS` (Standard 30) und schreibt nach `/data/output` und `status.json`.
3. Die Live-Seite (`/`, `/live`) liefert die Dateien unter `/output/...` aus. Die Pfade sind in der Datenbank konfigurierbar (`/api/paths`).

## Verarbeitungsregeln (camera_worker)

- **Tennis:** `input/tennis/webcam.jpg`, nur wenn größer als 80000 Bytes. Skalierung auf 896x672, Zuschnitt auf 896x504 (oben links), Ausgabe `output/tennis/webcam_live.jpg` (JPEG, Qualität 50). Die Quelle wird gelöscht.
- **Padel:** `input/padel/JJJJ/MM/TT/` des heutigen Tages. Je Kamera die letzte Datei (nach Dateiname) mit Präfix `Padel_00` bzw. `Padel_01`, größer als 20000 Bytes. Skalierung auf 896x504, Ausgabe `output/padel/webcam1_live.jpg` und `webcam2_live.jpg`. Beide Kameras werden benötigt.
- Logs rotieren (5 MiB, mehrere Backups). Zeilen älter als 48 Stunden werden stündlich entfernt.
- `process_single.py` und `process_pair.py` (Standard im Skript-Editor) werden vom Worker nicht verwendet.

## Bildquellen (app/snapshot.py, app/ftp_source.py)

Einstellungen liegen als JSON unter dem Schlüssel `snapshot_config` in der SQLite-Datenbank. Passwörter werden nicht ins Audit-Log geschrieben und in der API maskiert (`********`). Wird ein maskierter Wert zurückgeschickt, bleibt der gespeicherte erhalten.

| Schlüssel | Bedeutung |
|-----------|-----------|
| `mode` | `ftp` (nur Upload, kein Abruf) oder `snapshot` |
| `source` | `reolink`, `custom`, `curl`, `ftp` |
| `target` | `tennis`, `padel_00` oder `padel_01` |
| `interval` | Sekunden zwischen Abrufen, 10 bis 3600 |
| `host`, `port`, `https`, `channel`, `user`, `password` | Quelle `reolink` (Kanal 0 bis 15) |
| `url`, `user`, `password` | Quelle `custom` (Basic-Auth) |
| `verify_tls` | TLS-Prüfung für HTTP-Quellen, Standard aus |
| `command` | Quelle `curl`: curl- oder wget-Zeile |
| `ftp_proto` | `ftp`, `ftps` (explizit) oder `ftps-implicit` |
| `ftp_host`, `ftp_port` | Server und Port (leer: 21, bei implizitem FTPS 990) |
| `ftp_user`, `ftp_password` | Zugangsdaten; ohne Benutzer wird `anonymous` verwendet |
| `ftp_path` | Datei oder Verzeichnis mit `/` am Ende (neuestes Bild, Endungen jpg, jpeg, png, webp) |
| `ftp_passive`, `ftp_verify_tls` | passiver Modus (Standard an), TLS-Prüfung (Standard aus) |
| `timeout` | Zeitlimit in Sekunden, Standard 15 |

Ablauf pro Abruf: holen, Format erkennen (Magic Bytes: JPEG, PNG, WebP), Größe prüfen (5000 Bytes bis 15 MiB), bei PNG/WebP nach JPEG umwandeln (Qualität 92, Transparenz auf Weiß), atomar speichern. Tennis: `input/tennis/webcam.jpg`. Padel: `input/padel/JJJJ/MM/TT/Padel_XX_snap_HHMMSS.jpg`, die letzten 3 Dateien bleiben. Status in `config/snapshot_status.json`, Log in `snapshot.log`.

**curl-/wget-Zeile:** Sie wird mit `shlex` zerlegt und nie in einer Shell ausgeführt. Erlaubt sind URL, `-u`/`--user`/`--password`/`--http-user`/`--http-password`, `-H`/`--header`, `-k`/`--insecure`/`--no-check-certificate`, `-A`/`-U`/`--user-agent`, `--referer`, `-m`/`--max-time`/`-T`/`--timeout` (1 bis 120 s) sowie einige ignorierte Schalter (`-L`, `-s`, `-S`, `-q`, `-o`, `-O` und ähnliche). Alles andere, zusätzliche Argumente und URLs ohne http(s) werden abgelehnt.

**FTP-Abruf:** `ftplib`, optional mit TLS (`FTP_TLS`, bei implizit eine eigene Unterklasse). Bei TLS wird der Datenkanal geschützt (`PROT P`). Die Datei wird mit Größenlimit geladen, die Verbindung immer geschlossen. Host, Port, Pfad (ohne `..` und Steuerzeichen), Benutzer und Passwort werden vor dem Speichern geprüft.

## Authentifizierung

- Basic-Auth. Sobald Benutzer in der Datenbank existieren, gelten diese. Sonst gilt `ADMIN_USER` mit `ADMIN_PASSWORD` oder `ADMIN_PASS_HASH`.
- `/api/status` akzeptiert alternativ den Header `X-API-Key` (`API_KEY`).
- `GET /api/links` ist öffentlich (für die Live-Seite).
- `/api/env` maskiert Geheimnisse; `?reveal=1` zeigt sie und schreibt einen Audit-Eintrag.

## API

`/api/status`, `/api/info`, `/api/env`, `/api/theme`, `/api/image-path`, `/api/paths`, `/api/links`, `/api/cameras`, `/api/cameras/<id>/active`, `/api/users`, `/api/audit`, `/api/scripts`, `/api/scripts/<name>`, `/api/scripts/<name>/run` (30 s Zeitlimit), `/api/logs?file=<name>`, `/api/snapshot`, `/api/snapshot/test`. Skripte werden vor dem Speichern mit `py_compile` geprüft und vorher gesichert.

## Dateien

```
app/            main.py, wsgi.py, db.py, camera_worker.py, snapshot.py, ftp_source.py
config/         supervisord.conf, vsftpd.conf, vsftpd-990.conf, sshd_config, entrypoint.sh, sftpgo/
scripts/        entrypoint.sh, process_single.py, process_pair.py
web/            admin/theme-admin.html, assets/ (u. a. snapshot-admin.js), live/, themes/
_original/      Ursprungsdateien der Live-Seite (Logos, CSS, JS)
docker-compose.yml, Dockerfile, requirements.txt, .env.example
```

Abhängigkeiten: Flask 3.1.0, Werkzeug 3.1.3, Pillow 11.1.0, requests 2.32.3, gunicorn 22.0.0.

## Bekannte Grenzen

- Port 21 erzwingt kein TLS: Es sind sowohl FTP als auch explizites FTPS möglich.
- Selbstsignierte Zertifikate und TLS-Prüfung standardmäßig aus.
- Keine Sperre für interne Adressen beim Snapshot- und FTP-Abruf (Kameras im LAN).
- Der Abruf lädt bei jedem Intervall erneut, auch wenn sich das Bild nicht geändert hat.
- Nicht gegen echte Gegenstellen getestet: FTPS (explizit und implizit) und die Oberfläche im Browser.
