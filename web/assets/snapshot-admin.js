(function () {
  var $ = function (id) { return document.getElementById(id); };
  if (!$("snap-form")) return;

  // Zusaetzliche Quellen (curl/wget-Befehl, FTP/FTPS-Abruf): Auswahl und Felder werden hier ergaenzt
  (function addSources() {
    var sel = $("snap-source");
    [["curl", "curl-/wget-Befehl (einfuegen)"], ["ftp", "FTP-/FTPS-Server (Bild dort abholen)"]].forEach(function (p) {
      if (!sel.querySelector('option[value="' + p[0] + '"]')) {
        var o = document.createElement("option");
        o.value = p[0];
        o.textContent = p[1];
        sel.appendChild(o);
      }
    });
    var anchor = $("snap-custom");
    if (!$("snap-curl")) {
      var box = document.createElement("div");
      box.id = "snap-curl";
      box.style.display = "none";
      box.innerHTML =
        '<textarea id="snap-command" rows="4" spellcheck="false" ' +
        'placeholder="curl -u benutzer:passwort -k &quot;https://192.168.178.60/cgi-bin/api.cgi?cmd=Snap&amp;channel=0&quot;"></textarea>' +
        '<div class="hint">Eine curl- oder wget-Zeile einfügen (oder nur die URL). Sie wird nur ausgewertet, nie ausgeführt. ' +
        'Unterstützt: URL, -u/--user/--password, -H/--header, -k/--no-check-certificate, -A/-U, -m/-T, -L, -s/-q, -o/-O (ignoriert). ' +
        'Bildformate: JPEG, PNG, WebP (PNG/WebP werden zu JPEG umgewandelt). ' +
        'Passwörter werden nach dem Speichern maskiert; zum Ändern den Befehl komplett neu einfügen.</div>';
      anchor.parentNode.insertBefore(box, anchor.nextSibling);
      anchor = box;
    } else {
      anchor = $("snap-curl");
    }
    if (!$("snap-ftp")) {
      var f = document.createElement("div");
      f.id = "snap-ftp";
      f.style.display = "none";
      f.innerHTML =
        '<select id="snap-ftp-proto">' +
        '<option value="ftp">FTP (unverschlüsselt)</option>' +
        '<option value="ftps">FTPS explizit (AUTH TLS, Port 21)</option>' +
        '<option value="ftps-implicit">FTPS implizit (Port 990)</option>' +
        '</select>' +
        '<input type="text" id="snap-ftp-host" placeholder="FTP-Server, z. B. ftp.example.de oder 192.168.178.20" />' +
        '<input type="text" id="snap-ftp-port" placeholder="Port (leer = 21 bzw. 990 bei implizitem FTPS)" />' +
        '<input type="text" id="snap-ftp-user" placeholder="Benutzer" autocomplete="off" />' +
        '<input type="password" id="snap-ftp-pass" placeholder="Passwort" autocomplete="new-password" />' +
        '<input type="text" id="snap-ftp-path" placeholder="Pfad: /kamera/bild.jpg  oder Verzeichnis mit / am Ende, z. B. /kamera/ (neuestes Bild)" />' +
        '<label class="checkbox-row"><input type="checkbox" id="snap-ftp-passive" checked /> Passiver Modus (Standard)</label>' +
        '<label class="checkbox-row"><input type="checkbox" id="snap-ftp-verify" /> TLS-Zertifikat prüfen (aus bei selbstsigniert)</label>' +
        '<div class="hint">Der Server holt das Bild aktiv per FTP/FTPS ab. Format JPEG, PNG oder WebP. ' +
        'Bei einem Verzeichnis (Pfad endet auf /) wird das neueste Bild genommen. Reines FTP überträgt Passwort und Bild unverschlüsselt.</div>';
      anchor.parentNode.insertBefore(f, anchor.nextSibling);
    }
  })();

  function mode() {
    return document.querySelector('input[name="snap-mode"]:checked').value;
  }

  function applyVisibility() {
    var src = $("snap-source").value;
    var generic = (src === "curl" || src === "ftp") ? "none" : "";
    $("snap-reolink").style.display = src === "reolink" ? "" : "none";
    $("snap-custom").style.display = src === "custom" ? "" : "none";
    $("snap-curl").style.display = src === "curl" ? "" : "none";
    $("snap-ftp").style.display = src === "ftp" ? "" : "none";
    // Login steckt bei curl/wget im Befehl, bei FTP in den eigenen Feldern
    $("snap-user").style.display = generic;
    $("snap-pass").style.display = generic;
    $("snap-verify").parentNode.style.display = generic;
    $("snap-fields").style.opacity = mode() === "snapshot" ? "1" : "0.55";
  }

  function collect() {
    return {
      mode: mode(),
      source: $("snap-source").value,
      host: $("snap-host").value,
      port: $("snap-port").value,
      https: $("snap-https").checked,
      channel: $("snap-channel").value,
      url: $("snap-url").value,
      command: $("snap-command").value,
      ftp_proto: $("snap-ftp-proto").value,
      ftp_host: $("snap-ftp-host").value,
      ftp_port: $("snap-ftp-port").value,
      ftp_user: $("snap-ftp-user").value,
      ftp_password: $("snap-ftp-pass").value,
      ftp_path: $("snap-ftp-path").value,
      ftp_passive: $("snap-ftp-passive").checked,
      ftp_verify_tls: $("snap-ftp-verify").checked,
      user: $("snap-user").value,
      password: $("snap-pass").value,
      verify_tls: $("snap-verify").checked,
      interval: $("snap-interval").value,
      target: $("snap-target").value
    };
  }

  function fill(c, targets) {
    var sel = $("snap-target");
    if (targets && !sel.options.length) {
      Object.keys(targets).forEach(function (k) {
        var o = document.createElement("option");
        o.value = k;
        o.textContent = targets[k];
        sel.appendChild(o);
      });
    }
    document.querySelector('input[name="snap-mode"][value="' + c.mode + '"]').checked = true;
    $("snap-source").value = c.source;
    $("snap-host").value = c.host || "";
    $("snap-port").value = c.port || "";
    $("snap-https").checked = !!c.https;
    $("snap-channel").value = c.channel;
    $("snap-url").value = c.url || "";
    $("snap-command").value = c.command || "";
    $("snap-ftp-proto").value = c.ftp_proto || "ftp";
    $("snap-ftp-host").value = c.ftp_host || "";
    $("snap-ftp-port").value = c.ftp_port || "";
    $("snap-ftp-user").value = c.ftp_user || "";
    $("snap-ftp-pass").value = "";
    $("snap-ftp-pass").placeholder = c.ftp_password ? "(gespeichert – leer lassen zum Beibehalten)" : "Passwort";
    $("snap-ftp-path").value = c.ftp_path || "";
    $("snap-ftp-passive").checked = c.ftp_passive !== false;
    $("snap-ftp-verify").checked = !!c.ftp_verify_tls;
    $("snap-user").value = c.user || "";
    $("snap-pass").value = "";
    $("snap-pass").placeholder = c.password ? "(gespeichert – leer lassen zum Beibehalten)" : "Passwort";
    $("snap-verify").checked = !!c.verify_tls;
    $("snap-interval").value = c.interval;
    sel.value = c.target;
    applyVisibility();
  }

  function renderStatus(st) {
    var lines = [];
    if (st && st.last_run) {
      lines.push((st.ok ? "OK    " : "FEHLER") + "  " + st.last_run + "  " + (st.message || ""));
      if (st.last_success) lines.push("Letzter Erfolg: " + st.last_success + "  " + (st.file || ""));
    } else {
      lines.push("(noch kein Abruf durchgeführt)");
    }
    $("snap-status-view").textContent = lines.join("\n");
  }

  async function load() {
    try {
      var r = await fetch("/api/snapshot");
      var d = await r.json();
      if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
      fill(d.config, d.targets);
      renderStatus(d.status);
    } catch (e) {
      $("snap-msg").textContent = "❌ Fehler beim Laden: " + e;
    }
  }

  async function refreshStatus() {
    try {
      var r = await fetch("/api/snapshot");
      if (r.ok) renderStatus((await r.json()).status);
    } catch (e) { /* ignorieren */ }
  }

  $("snap-source").addEventListener("change", applyVisibility);
  Array.prototype.forEach.call(document.querySelectorAll('input[name="snap-mode"]'), function (el) {
    el.addEventListener("change", applyVisibility);
  });

  $("snap-form").addEventListener("submit", async function (ev) {
    ev.preventDefault();
    try {
      var r = await fetch("/api/snapshot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collect())
      });
      var d = await r.json();
      if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
      $("snap-msg").textContent = "✅ Gespeichert – Modus: " + d.config.mode +
        (d.config.mode === "snapshot" ? " (Abruf startet innerhalb weniger Sekunden)" : " (kein Abruf, nur FTP)");
      fill(d.config);
      if (typeof loadAudit === "function") loadAudit();
    } catch (e) {
      $("snap-msg").textContent = "❌ " + e.message;
    }
  });

  $("snap-test").addEventListener("click", async function () {
    $("snap-msg").textContent = "⏳ Test-Abruf läuft…";
    try {
      var r = await fetch("/api/snapshot/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collect())
      });
      var d = await r.json();
      $("snap-msg").textContent = (d.ok ? "✅ " : "❌ ") + (d.message || d.error || ("HTTP " + r.status));
    } catch (e) {
      $("snap-msg").textContent = "❌ " + e;
    }
  });

  load();
  setInterval(refreshStatus, 10000);
})();
