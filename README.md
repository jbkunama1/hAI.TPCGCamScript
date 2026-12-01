# hAI.TPCGCamScript

> **Status: archiviert** (Endstand 2026-12-01). Das Projekt wird nicht mehr weiterentwickelt.

Containerisierter Dienst für die TPCG-Live-Kameras. Er nimmt Kamerabilder per FTP, FTPS oder SFTP an oder holt sie aktiv ab, schneidet sie zu und liefert sie über eine Live-Seite aus. Verwaltet wird alles über eine Web-Oberfläche mit Basic-Auth.

## Dienste und Ports

Ein Container, gestartet über `supervisord`:

| Extern | Intern | Programm | Zweck |
|--------|--------|----------|-------|
| 8067 | 8080 | gunicorn (Flask) | Admin-Oberfläche, API, Live-Seite |
| 21 | 21 | vsftpd | FTP und explizites FTPS (TLS wird **nicht** erzwungen) |
| 9900 | 990 | vsftpd-990 | implizites FTPS (TLS erzwungen) |
| 2222 | 22 | sshd | SFTP |
| 30000-30010 | gleich | vsftpd | passive Ports (Port 21: 30000-30005, Port 990: 30006-30010) |

Weitere Programme im Container: `camera_worker` (Bildverarbeitung) und `snapshot_worker` (aktiver Bildabruf).

Die TLS-Zertifikate sind selbstsigniert (ssl-cert-snakeoil). Reines FTP auf Port 21 ist unverschlüsselt; nimm FTPS oder SFTP, wenn möglich.

## Bildquellen

Unter **Admin → Bildquelle** wählst du, woher die Bilder kommen:

- **FTP-Upload:** Die Kameras laden selbst per FTP, FTPS oder SFTP hoch. Der Server holt nichts.
- **Snapshot-Abruf:** Der `snapshot_worker` holt im eingestellten Intervall (10 bis 3600 Sekunden) ein Bild und legt es wie einen Upload in `/data/input` ab. Quellen:
  - `reolink`: Die URL wird aus Host, Port, Kanal, Benutzer und Passwort gebaut.
  - `custom`: eine fertige http(s)-URL, optional mit Basic-Auth.
  - `curl`: eine eingefügte curl- oder wget-Zeile. Sie wird nur ausgewertet, nie ausgeführt. Unterstützt sind URL, `-u`/`--user`/`--password`, `-H`, `-k`/`--no-check-certificate`, `-A`/`-U` und `-m`/`-T`. Unbekannte Optionen, Pipes und Nicht-http(s)-URLs werden abgelehnt.
  - `ftp`: Der Worker verbindet sich aktiv per FTP, explizitem FTPS oder implizitem FTPS (Port 990) mit einem anderen Server. Der Pfad ist eine Datei oder ein Verzeichnis mit `/` am Ende (dann wird das neueste Bild genommen).

Bildformate: JPEG, PNG und WebP, erkannt am Dateiinhalt. PNG und WebP werden zu JPEG umgewandelt. Erlaubt sind 5 KB bis 15 MB. Passwörter werden nach dem Speichern maskiert angezeigt. Mit „Test-Abruf“ prüfst du die Einstellungen, ohne zu speichern.

## Verarbeitung

Der `camera_worker` läuft alle 30 Sekunden (`PROCESS_INTERVAL_SECONDS`):

- **Tennis:** `input/tennis/webcam.jpg` (größer als 80 KB) wird auf 896x672 skaliert, auf 896x504 zugeschnitten und als `output/tennis/webcam_live.jpg` (JPEG, Qualität 50) gespeichert. Die Quelldatei wird danach gelöscht.
- **Padel:** Aus `input/padel/JJJJ/MM/TT/` werden die neuesten Dateien mit Präfix `Padel_00` und `Padel_01` (jeweils größer als 20 KB) auf 896x504 skaliert und als `output/padel/webcam1_live.jpg` und `webcam2_live.jpg` gespeichert.

Die Skripte `process_single.py` und `process_pair.py` im Skript-Editor werden vom `camera_worker` nicht aufgerufen. Du kannst sie im Editor bearbeiten und manuell ausführen.

## Schnellstart

1. `.env.example` nach `.env` kopieren und Passwörter, API-Key und `PASV_ADDRESS` (öffentliche IP oder Hostname) setzen.
2. Das externe Docker-Netzwerk anlegen: `docker network create highfishNetwork`.
3. Starten: `docker compose up -d --build`. Die Daten liegen auf dem Host unter `/opt/hai-tpcg-cam-script/data`.
4. Admin-Oberfläche öffnen: `http://<host>:8067/admin`. Die Live-Seite ist unter `/live` erreichbar.

## Konfiguration (.env)

| Variable | Bedeutung |
|----------|-----------|
| `TZ` | Zeitzone, Standard `Europe/Berlin` |
| `ADMIN_USER`, `ADMIN_PASSWORD`, `ADMIN_PASS_HASH` | Admin-Login, solange keine Benutzer in der Datenbank sind |
| `API_KEY` | Schlüssel für `/api/status` (Header `X-API-Key`) |
| `FTP_USER`, `FTP_PASS` | Zugang für FTP, FTPS und SFTP, wird bei jedem Start gesetzt |
| `PASV_ADDRESS` | Adresse für passive FTP-Verbindungen |
| `TRANSFER_USER`, `TRANSFER_PASSWORD` | Zugang des ausgelagerten Transfer-Containers |
| `PUBLIC_BASE_URL` | öffentliche Adresse der Live-Seite |
| `PROCESS_INTERVAL_SECONDS`, `WORKER_LOG_INTERVAL_SECONDS` | Takt des Workers (30) und Abstand der Routine-Logzeile (300) |

In `.env.example` stehen zusätzlich `TRANSFER_ADMIN_USER` und `TRANSFER_ADMIN_PASSWORD` für einen getrennten SFTPGo-Container (v2.7.5). Dessen Konfiguration liegt in `config/sftpgo`.

## Admin-Oberfläche und API

Tabs: System, Umgebung, Theme, Benutzer, Kameras, Bildquelle, Bildpfade, Links, Skripte, Audit, Logs. Die Live-Seite bietet 19 Themes zur Auswahl.

Alle Endpunkte außer `/api/links` (GET) verlangen Basic-Auth. `/api/status` akzeptiert alternativ den API-Key.

- `GET /api/status`, `GET /api/info`, `GET /api/env` (mit `?reveal=1` im Klartext, wird im Audit protokolliert)
- `GET`/`POST /api/theme`, `GET /api/image-path`, `GET`/`POST /api/paths`
- `GET`/`POST /api/links`, `DELETE /api/links/<id>`
- `GET`/`POST /api/cameras`, `POST /api/cameras/<id>/active`, `DELETE /api/cameras/<id>`
- `GET`/`POST /api/users`, `DELETE /api/users/<id>`, `GET /api/audit`
- `GET /api/scripts`, `GET`/`POST /api/scripts/<name>`, `POST /api/scripts/<name>/run`
- `GET /api/logs?file=<name>`
- `GET`/`POST /api/snapshot`, `POST /api/snapshot/test`

## Verzeichnisse im Container

```
/data
├─ input/     Eingehende Bilder (FTP-Upload und Snapshot-Abruf)
├─ output/    Verarbeitete Bilder und status.json
├─ scripts/   Editierbare Python-Skripte
├─ backups/   Skript-Backups bei jedem Speichern
├─ logs/      app, worker, snapshot, vsftpd, sshd und weitere (rotierend, 48 Stunden)
└─ config/    SQLite-Datenbank, Snapshot-Status
```

## Sicherheit und Teststatus

- Der Snapshot-Abruf hat keine Sperre für interne Adressen, weil die Kameras im LAN stehen. Die Quelle kann nur ein angemeldeter Admin setzen.
- Die Zertifikatsprüfung ist bei Snapshot-Abruf und FTP-Abruf standardmäßig aus (selbstsignierte Zertifikate).
- Getestet sind der curl-/wget-Parser, die Bildumwandlung und der FTP-Abruf (gegen einen lokalen Test-Server). FTPS und die Oberfläche im Browser wurden nicht gegen echte Gegenstellen geprüft.

Details stehen in `hAI.TPCGCamScript-SPEC.md`.

## Lizenz

MIT, siehe `LICENSE`.
