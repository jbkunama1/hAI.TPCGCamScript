"""FTP/FTPS-Client: holt ein Bild von einem fremden Server (Quelle 'ftp' im Snapshot-Worker)."""

import ftplib
import io
import ssl

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
PROTOS = ("ftp", "ftps", "ftps-implicit")


class ImplicitFTPTLS(ftplib.FTP_TLS):
    """FTPS mit implizitem TLS (meist Port 990)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._sock = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value):
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value, server_hostname=self.host)
        self._sock = value


class _TooBig(Exception):
    pass


def _pick_newest(ftp, directory):
    """Neuestes Bild im Verzeichnis (MLSD-Zeitstempel, sonst hoechster Dateiname)."""
    cands = []
    try:
        for name, facts in ftp.mlsd(directory, facts=["type", "modify"]):
            if facts.get("type", "file") == "file" and name.lower().endswith(IMG_EXT):
                cands.append((facts.get("modify", ""), name))
    except ftplib.all_errors:
        cands = []
    if not cands:
        for entry in ftp.nlst(directory):
            name = entry.rstrip("/").split("/")[-1]
            if name.lower().endswith(IMG_EXT):
                cands.append(("", name))
    if not cands:
        raise ValueError("Im FTP-Verzeichnis liegt kein Bild (jpg, png, webp)")
    return max(cands)[1]


def fetch_ftp(cfg, max_bytes):
    """Rueckgabe: (bytes, Dateiname). Wirft ValueError oder ftplib-Fehler."""
    proto = cfg.get("ftp_proto", "ftp")
    host = cfg.get("ftp_host", "")
    path = cfg.get("ftp_path", "")
    if proto not in PROTOS:
        raise ValueError("FTP-Protokoll ungueltig")
    if not host:
        raise ValueError("Kein FTP-Host konfiguriert")
    if not path:
        raise ValueError("Kein FTP-Pfad konfiguriert")
    timeout = int(cfg.get("timeout", 15))
    tls = proto != "ftp"
    raw_port = str(cfg.get("ftp_port", "")).strip()
    port = int(raw_port) if raw_port else (990 if proto == "ftps-implicit" else 21)

    if tls:
        ctx = ssl.create_default_context()
        if not cfg.get("ftp_verify_tls"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        cls = ImplicitFTPTLS if proto == "ftps-implicit" else ftplib.FTP_TLS
        ftp = cls(context=ctx, timeout=timeout)
    else:
        ftp = ftplib.FTP(timeout=timeout)

    try:
        ftp.connect(host, port)
        ftp.login(cfg.get("ftp_user") or "anonymous", cfg.get("ftp_password") or "")
        if tls:
            ftp.prot_p()
        ftp.set_pasv(bool(cfg.get("ftp_passive", True)))
        ftp.voidcmd("TYPE I")

        if path.endswith("/"):
            name = _pick_newest(ftp, path)
            remote = path + name
        else:
            remote = path
            name = path.rsplit("/", 1)[-1]

        buf = io.BytesIO()

        def _chunk(block):
            buf.write(block)
            if buf.tell() > max_bytes:
                raise _TooBig()

        try:
            ftp.retrbinary("RETR " + remote, _chunk)
        except _TooBig:
            raise ValueError(f"Datei groesser als {max_bytes} Bytes")
        return buf.getvalue(), name
    finally:
        try:
            ftp.quit()
        except Exception:
            try:
                ftp.close()
            except Exception:
                pass
