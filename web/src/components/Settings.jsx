import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { AI_STATE_LABELS, aiBackendLabel, formatDateTime } from "../format.js";
import { ErrorBox, Spinner, StatusPill } from "./ui.jsx";

function formatUptime(seconds) {
  const total = Math.max(0, Number(seconds || 0));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) return `${days} T ${hours} h ${minutes} min`;
  if (hours > 0) return `${hours} h ${minutes} min`;
  return `${minutes} min`;
}

const AI_TONES = {
  ready: "ok",
  loading: "warn",
  error: "danger",
  disabled: "neutral",
  idle: "neutral",
};

const NOTIFY_CATEGORY_OPTIONS = [
  { id: "animal", label: "Tiere" },
  { id: "person", label: "Menschen" },
  { id: "vehicle", label: "Fahrzeuge" },
  { id: "blank", label: "Leer" },
  { id: "unknown", label: "Unbekannt" },
];

export default function Settings({ onChanged }) {
  const [form, setForm] = useState(null);
  const [system, setSystem] = useState(null);
  const [ai, setAi] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState("");
  const [retrying, setRetrying] = useState(false);
  const [testingNotify, setTestingNotify] = useState(false);
  const [testResults, setTestResults] = useState(null);

  const loadRuntime = useCallback(async () => {
    try {
      const [sys, aiData] = await Promise.all([api("/api/system"), api("/api/ai/status")]);
      setSystem(sys);
      setAi(aiData);
      setError("");
    } catch (err) {
      setError(err.message || "Systemstatus konnte nicht geladen werden");
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [settingsData, sys, aiData] = await Promise.all([
          api("/api/settings"),
          api("/api/system"),
          api("/api/ai/status"),
        ]);
        if (cancelled) return;
        setForm(settingsData.settings);
        setSystem(sys);
        setAi(aiData);
      } catch (err) {
        if (!cancelled) setError(err.message || "Einstellungen konnten nicht geladen werden");
      }
    })();
    const timer = setInterval(loadRuntime, 10000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [loadRuntime]);

  function update(key, value) {
    setForm((prev) => ({ ...prev, [key]: value }));
    setSaved("");
  }

  function notifyCategories() {
    return String(form?.notify_categories || "")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
  }

  function toggleCategory(category) {
    const current = notifyCategories();
    const next = current.includes(category)
      ? current.filter((item) => item !== category)
      : [...current, category];
    update("notify_categories", next.join(","));
  }

  function notificationPayload() {
    return {
      notify_enabled: Boolean(form.notify_enabled),
      notify_ntfy_server: String(form.notify_ntfy_server || ""),
      notify_ntfy_topic: String(form.notify_ntfy_topic || ""),
      notify_ntfy_token: String(form.notify_ntfy_token || ""),
      notify_public_url: String(form.notify_public_url || ""),
      notify_webhook_url: String(form.notify_webhook_url || ""),
      notify_webhook_secret: String(form.notify_webhook_secret || ""),
      notify_mqtt_enabled: Boolean(form.notify_mqtt_enabled),
      notify_mqtt_host: String(form.notify_mqtt_host || ""),
      notify_mqtt_port: Number(form.notify_mqtt_port || 1883),
      notify_mqtt_username: String(form.notify_mqtt_username || ""),
      notify_mqtt_password: String(form.notify_mqtt_password || ""),
      notify_mqtt_prefix: String(form.notify_mqtt_prefix || "wildwacht"),
      notify_mqtt_discovery_prefix: String(form.notify_mqtt_discovery_prefix || "homeassistant"),
      notify_mqtt_discovery: Boolean(form.notify_mqtt_discovery),
      notify_categories: String(form.notify_categories || "animal"),
      notify_species: String(form.notify_species || ""),
      notify_min_confidence: Number(form.notify_min_confidence || 0),
    };
  }

  async function save() {
    if (!form) return;
    setSaving(true);
    setError("");
    setSaved("");
    try {
      const data = await api("/api/settings", {
        method: "PUT",
        body: {
          retention_days: Number(form.retention_days),
          clip_enabled: Boolean(form.clip_enabled),
          clip_seconds: Number(form.clip_seconds),
          clip_preroll_seconds: Number(form.clip_preroll_seconds),
          burst_frames: Number(form.burst_frames),
          burst_interval_ms: Number(form.burst_interval_ms),
          drop_blank_events: Boolean(form.drop_blank_events),
          storage_quota_mb: Number(form.storage_quota_mb),
          country: String(form.country || "").toUpperCase(),
          ...notificationPayload(),
        },
      });
      setForm(data.settings);
      setSaved("Einstellungen gespeichert.");
      onChanged?.();
      await loadRuntime();
    } catch (err) {
      setError(err.message || "Speichern fehlgeschlagen");
    } finally {
      setSaving(false);
    }
  }

  async function testNotifications() {
    if (!form) return;
    setTestingNotify(true);
    setTestResults(null);
    setError("");
    try {
      const data = await api("/api/notify/test", {
        method: "POST",
        body: notificationPayload(),
      });
      setTestResults(data.results || []);
    } catch (err) {
      setError(err.message || "Testnachricht fehlgeschlagen");
    } finally {
      setTestingNotify(false);
    }
  }

  async function retryAi() {
    setRetrying(true);
    try {
      const data = await api("/api/ai/retry", { method: "POST" });
      setAi(data);
      await loadRuntime();
    } catch (err) {
      setError(err.message || "KI konnte nicht neu geladen werden");
    } finally {
      setRetrying(false);
    }
  }

  if (!form && !error) return <Spinner label="Lade Einstellungen …" />;

  const aiState = ai?.state || "idle";
  const notifyStatus = system?.notifications;
  const categories = notifyCategories();

  return (
    <div className="stack">
      <ErrorBox message={error} onRetry={loadRuntime} />

      <div className="settings-grid">
        <div className="stack">
          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Aufbewahrung &amp; Aufnahme</h2>
                <p className="muted small">Gilt für alle Kameras</p>
              </div>
            </div>
            {form ? (
              <div className="form-grid single">
                <label className="field">
                  <span>Aufbewahrung (Tage)</span>
                  <input
                    type="number"
                    min="1"
                    max="3650"
                    value={form.retention_days}
                    onChange={(e) => update("retention_days", Number(e.target.value))}
                  />
                  <small className="muted">
                    Ältere Ereignisse werden inklusive Fotos, Burst-Bildern und Clips automatisch gelöscht.
                  </small>
                </label>

                <label className="check-line">
                  <input
                    type="checkbox"
                    checked={Boolean(form.clip_enabled)}
                    onChange={(e) => update("clip_enabled", e.target.checked)}
                  />
                  Kurze Videoclips bei Ereignissen aufnehmen (H.264, benötigt ffmpeg)
                </label>

                <div className="field-pair">
                  <label className="field">
                    <span>Clip-Länge (Sekunden)</span>
                    <input
                      type="number"
                      min="1"
                      max="60"
                      value={form.clip_seconds}
                      disabled={!form.clip_enabled}
                      onChange={(e) => update("clip_seconds", Number(e.target.value))}
                    />
                  </label>
                  <label className="field">
                    <span>Pre-Roll (Sekunden)</span>
                    <input
                      type="number"
                      min="0"
                      max="10"
                      value={form.clip_preroll_seconds}
                      disabled={!form.clip_enabled}
                      onChange={(e) => update("clip_preroll_seconds", Number(e.target.value))}
                    />
                  </label>
                </div>
                <small className="muted">
                  Pre-Roll puffert Bilder vor der Bewegung, damit das Tier im Clip nicht erst
                  auftaucht, wenn es schon fast weg ist.
                </small>

                <div className="field-pair">
                  <label className="field">
                    <span>Bilder pro Ereignis (Burst)</span>
                    <select
                      value={form.burst_frames}
                      onChange={(e) => update("burst_frames", Number(e.target.value))}
                    >
                      {[1, 2, 3, 4, 5].map((count) => (
                        <option key={count} value={count}>
                          {count} {count === 1 ? "Bild" : "Bilder"}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    <span>Abstand (ms)</span>
                    <input
                      type="number"
                      min="100"
                      max="5000"
                      step="100"
                      value={form.burst_interval_ms}
                      disabled={Number(form.burst_frames) <= 1}
                      onChange={(e) => update("burst_interval_ms", Number(e.target.value))}
                    />
                  </label>
                </div>
                <small className="muted">
                  Die KI prüft alle Burst-Bilder und übernimmt das beste Ergebnis (z. B. das Bild,
                  auf dem das Tier klar zu sehen ist).
                </small>

                <label className="check-line">
                  <input
                    type="checkbox"
                    checked={Boolean(form.drop_blank_events)}
                    onChange={(e) => update("drop_blank_events", e.target.checked)}
                  />
                  „Leer“-Ereignisse nach der KI-Analyse automatisch löschen
                </label>

                <label className="field">
                  <span>Speicherkontingent für Medien (MB, 0 = unbegrenzt)</span>
                  <input
                    type="number"
                    min="0"
                    max="10000000"
                    value={form.storage_quota_mb}
                    onChange={(e) => update("storage_quota_mb", Number(e.target.value))}
                  />
                  <small className="muted">
                    Bei Überschreitung werden die ältesten Ereignisse inklusive Bilder/Clips
                    entfernt, bis das Limit wieder eingehalten ist.
                  </small>
                </label>

                <label className="field">
                  <span>Ländercode für KI-Geofencing</span>
                  <input
                    type="text"
                    maxLength={3}
                    value={form.country}
                    onChange={(e) => update("country", e.target.value.toUpperCase())}
                    placeholder="DEU"
                  />
                  <small className="muted">
                    ISO-3166-1-alpha-3 (Deutschland = DEU). SpeciesNet filtert damit unplausible
                    Arten anderer Kontinente heraus.
                  </small>
                </label>
              </div>
            ) : null}
          </div>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Benachrichtigungen</h2>
                <p className="muted small">ntfy, Webhook und MQTT/Home Assistant</p>
              </div>
              {notifyStatus ? (
                <span className="badge badge-neutral">
                  {notifyStatus.ntfy || notifyStatus.webhook || notifyStatus.mqtt
                    ? "konfiguriert"
                    : "inaktiv"}
                </span>
              ) : null}
            </div>
            {form ? (
              <div className="form-grid single">
                <label className="check-line">
                  <input
                    type="checkbox"
                    checked={Boolean(form.notify_enabled)}
                    onChange={(e) => update("notify_enabled", e.target.checked)}
                  />
                  Push-Benachrichtigungen per ntfy / Webhook aktivieren
                </label>

                <div className="notify-section">
                  <div className="notify-section-title">ntfy</div>
                  <div className="field-pair">
                    <label className="field">
                      <span>Server</span>
                      <input
                        type="text"
                        value={form.notify_ntfy_server}
                        placeholder="https://ntfy.sh"
                        onChange={(e) => update("notify_ntfy_server", e.target.value)}
                      />
                    </label>
                    <label className="field">
                      <span>Topic</span>
                      <input
                        type="text"
                        value={form.notify_ntfy_topic}
                        placeholder="z. B. wildwacht-hof"
                        onChange={(e) => update("notify_ntfy_topic", e.target.value)}
                      />
                    </label>
                  </div>
                  <label className="field">
                    <span>Access-Token (optional)</span>
                    <input
                      type="password"
                      value={form.notify_ntfy_token}
                      autoComplete="off"
                      onChange={(e) => update("notify_ntfy_token", e.target.value)}
                    />
                  </label>
                </div>

                <div className="notify-section">
                  <div className="notify-section-title">Webhook</div>
                  <label className="field">
                    <span>URL</span>
                    <input
                      type="text"
                      value={form.notify_webhook_url}
                      placeholder="https://example.local/webhook"
                      onChange={(e) => update("notify_webhook_url", e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>Geheimer Header (optional, X-WildWacht-Secret)</span>
                    <input
                      type="password"
                      value={form.notify_webhook_secret}
                      autoComplete="off"
                      onChange={(e) => update("notify_webhook_secret", e.target.value)}
                    />
                  </label>
                </div>

                <div className="notify-section">
                  <div className="notify-section-title">MQTT / Home Assistant</div>
                  <label className="check-line">
                    <input
                      type="checkbox"
                      checked={Boolean(form.notify_mqtt_enabled)}
                      onChange={(e) => update("notify_mqtt_enabled", e.target.checked)}
                    />
                    MQTT-Veröffentlichung aktivieren (inkl. Home-Assistant-Discovery)
                  </label>
                  <div className="field-pair">
                    <label className="field">
                      <span>Broker-Host</span>
                      <input
                        type="text"
                        value={form.notify_mqtt_host}
                        placeholder="192.168.1.10"
                        onChange={(e) => update("notify_mqtt_host", e.target.value)}
                      />
                    </label>
                    <label className="field">
                      <span>Port</span>
                      <input
                        type="number"
                        min="1"
                        max="65535"
                        value={form.notify_mqtt_port}
                        onChange={(e) => update("notify_mqtt_port", Number(e.target.value))}
                      />
                    </label>
                  </div>
                  <div className="field-pair">
                    <label className="field">
                      <span>Benutzer (optional)</span>
                      <input
                        type="text"
                        value={form.notify_mqtt_username}
                        autoComplete="off"
                        onChange={(e) => update("notify_mqtt_username", e.target.value)}
                      />
                    </label>
                    <label className="field">
                      <span>Passwort (optional)</span>
                      <input
                        type="password"
                        value={form.notify_mqtt_password}
                        autoComplete="off"
                        onChange={(e) => update("notify_mqtt_password", e.target.value)}
                      />
                    </label>
                  </div>
                  <div className="field-pair">
                    <label className="field">
                      <span>Topic-Präfix</span>
                      <input
                        type="text"
                        value={form.notify_mqtt_prefix}
                        placeholder="wildwacht"
                        onChange={(e) => update("notify_mqtt_prefix", e.target.value)}
                      />
                    </label>
                    <label className="field">
                      <span>Discovery-Präfix</span>
                      <input
                        type="text"
                        value={form.notify_mqtt_discovery_prefix}
                        placeholder="homeassistant"
                        onChange={(e) =>
                          update("notify_mqtt_discovery_prefix", e.target.value)
                        }
                      />
                    </label>
                  </div>
                  <label className="check-line">
                    <input
                      type="checkbox"
                      checked={Boolean(form.notify_mqtt_discovery)}
                      onChange={(e) => update("notify_mqtt_discovery", e.target.checked)}
                    />
                    Home-Assistant-Discovery-Nachrichten senden
                  </label>
                </div>

                <div className="notify-section">
                  <div className="notify-section-title">Filter</div>
                  <div className="category-checks">
                    {NOTIFY_CATEGORY_OPTIONS.map((item) => (
                      <label key={item.id} className="check-line inline">
                        <input
                          type="checkbox"
                          checked={categories.includes(item.id)}
                          onChange={() => toggleCategory(item.id)}
                        />
                        {item.label}
                      </label>
                    ))}
                  </div>
                  <label className="field">
                    <span>Nur diese Arten (kommagetrennt, leer = alle)</span>
                    <input
                      type="text"
                      value={form.notify_species}
                      placeholder="z. B. Reh, Fuchs, Waschbär"
                      onChange={(e) => update("notify_species", e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>Mindest-Konfidenz</span>
                    <input
                      type="number"
                      min="0"
                      max="1"
                      step="0.05"
                      value={form.notify_min_confidence}
                      onChange={(e) =>
                        update("notify_min_confidence", Number(e.target.value))
                      }
                    />
                    <small className="muted">0 = alle, 0,5 = nur ab 50 % Konfidenz.</small>
                  </label>
                  <label className="field">
                    <span>Basis-URL für Links (optional)</span>
                    <input
                      type="text"
                      value={form.notify_public_url}
                      placeholder="http://10.120.1.59:8786"
                      onChange={(e) => update("notify_public_url", e.target.value)}
                    />
                  </label>
                </div>

                {testResults ? (
                  <div className="notify-test-results">
                    {testResults.map((item, index) => (
                      <div
                        key={`${item.channel}-${index}`}
                        className={`test-result ${item.ok ? "ok" : "fail"}`}
                      >
                        {item.ok ? "✓" : "✕"} {item.channel}: {item.message}
                      </div>
                    ))}
                  </div>
                ) : null}

                {notifyStatus ? (
                  <div className="muted small">
                    Status: ntfy {notifyStatus.ntfy ? "aktiv" : "aus"} · Webhook{" "}
                    {notifyStatus.webhook ? "aktiv" : "aus"} · MQTT{" "}
                    {notifyStatus.mqtt
                      ? notifyStatus.mqtt_connected
                        ? "verbunden"
                        : "nicht verbunden"
                      : "aus"}
                    {notifyStatus.notify_errors > 0
                      ? ` · ${notifyStatus.notify_errors} Fehler`
                      : ""}
                    {notifyStatus.last_error ? ` · ${notifyStatus.last_error}` : ""}
                  </div>
                ) : null}

                <div className="action-row">
                  <button
                    className="btn primary"
                    onClick={save}
                    disabled={saving || testingNotify}
                  >
                    {saving ? "Speichere …" : "Einstellungen speichern"}
                  </button>
                  <button
                    className="btn ghost"
                    onClick={testNotifications}
                    disabled={testingNotify || saving}
                  >
                    {testingNotify ? "Sende Test …" : "Testnachricht senden"}
                  </button>
                  {saved ? <span className="saved-note">✓ {saved}</span> : null}
                </div>
              </div>
            ) : null}
          </div>
        </div>

        <div className="stack">
          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>KI-Erkennung</h2>
                <p className="muted small">SpeciesNet – Artenklassifikation mit Geofencing</p>
              </div>
              <StatusPill state={aiState} labels={AI_STATE_LABELS} toneMap={AI_TONES} />
            </div>
            {ai ? (
              <>
                <div className="kv-list">
                  <div><span className="muted">Backend</span><span>{aiBackendLabel(ai.backend)}</span></div>
                  <div><span className="muted">Geofencing</span><span>{ai.country}</span></div>
                  <div><span className="muted">Modell</span><span className="break">{ai.model || "SpeciesNet v4.0.3b ONNX"}</span></div>
                  <div><span className="muted">Warteschlange</span><span>{ai.pending ?? 0} ausstehend</span></div>
                  {ai.loaded_at ? (
                    <div><span className="muted">Geladen</span><span>{formatDateTime(ai.loaded_at)}</span></div>
                  ) : null}
                </div>
                {ai.message ? (
                  <div className={`banner ${aiState === "error" ? "banner-danger" : "banner-info"} small-banner`}>
                    {ai.message}
                  </div>
                ) : null}
                {aiState === "error" ? (
                  <button className="btn ghost" onClick={retryAi} disabled={retrying}>
                    {retrying ? "Lade neu …" : "Modell erneut laden"}
                  </button>
                ) : null}
                <p className="muted small">
                  Beim ersten Start lädt WildWacht das SpeciesNet-ONNX-Modell (~215 MB) einmalig
                  herunter (danach lokal gecacht). Ereignisse werden sofort gespeichert und nach der
                  Klassifikation ergänzt – auf CPU meist in wenigen Sekunden pro Ereignis.
                </p>
              </>
            ) : null}
          </div>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>System</h2>
                <p className="muted small">Laufzeit und Speicher</p>
              </div>
            </div>
            {system ? (
              <div className="kv-list">
                <div><span className="muted">Version</span><span>WildWacht {system.version}</span></div>
                <div><span className="muted">Datenverzeichnis</span><span className="break">{system.data_dir}</span></div>
                <div><span className="muted">Datenbank</span><span>{system.database_size_mb} MB</span></div>
                <div><span className="muted">Medien</span><span>{system.media_files} Dateien · {system.media_size_mb} MB</span></div>
                <div><span className="muted">Festplatte</span><span>{system.disk_free_gb} GB frei von {system.disk_total_gb} GB</span></div>
                <div><span className="muted">Laufzeit</span><span>{formatUptime(system.uptime_seconds)}</span></div>
                <div><span className="muted">Hintergrunddienste</span><span>{system.workers ? "aktiv" : "inaktiv"}</span></div>
                {system.auth_enabled ? (
                  <div><span className="muted">Zugriffsschutz</span><span>HTTP-Basic aktiv</span></div>
                ) : null}
              </div>
            ) : null}
            <div className="disk-bar">
              <div
                className={`disk-fill ${system && system.disk_used_percent > 90 ? "danger" : system && system.disk_used_percent > 75 ? "warn" : ""}`}
                style={{ width: `${Math.min(100, Number(system?.disk_used_percent || 0))}%` }}
              />
            </div>
            <div className="muted small">{system?.disk_used_percent ?? 0} % belegt</div>
          </div>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Über WildWacht</h2>
              </div>
            </div>
            <p className="muted small">
              WildWacht ist eine eigenständige Wildkamera-Lösung für RTSP-Streams – ohne Frigate
              oder andere NVR-Pflicht. Bewegungen werden lokal erkannt, Snapshots und optionale
              Clips gespeichert und Tiere per SpeciesNet (u. a. Reh, Hase, Fuchs, Waschbär,
              Dachs, Wildschwein) bestimmt.
            </p>
            <p className="muted small">
              Standardmäßig ohne Login – nur im LAN/VPN betreiben oder den optionalen
              HTTP-Basic-Schutz in der Laufzeitkonfiguration aktivieren. Kamera-Zugangsdaten
              stehen in der SQLite-Datenbank im Datenverzeichnis.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
