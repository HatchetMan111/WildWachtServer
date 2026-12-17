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

export default function Settings({ onChanged }) {
  const [form, setForm] = useState(null);
  const [system, setSystem] = useState(null);
  const [ai, setAi] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState("");
  const [retrying, setRetrying] = useState(false);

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
          country: String(form.country || "").toUpperCase(),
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

  return (
    <div className="stack">
      <ErrorBox message={error} onRetry={loadRuntime} />

      <div className="settings-grid">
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
                  Ältere Ereignisse werden inklusive Fotos und Clips automatisch gelöscht.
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

              <div className="action-row">
                <button className="btn primary" onClick={save} disabled={saving}>
                  {saving ? "Speichere …" : "Einstellungen speichern"}
                </button>
                {saved ? <span className="saved-note">✓ {saved}</span> : null}
              </div>
            </div>
          ) : null}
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
              Oberfläche ohne Login – nur im LAN/VPN betreiben. Kamera-Zugangsdaten stehen in der
              SQLite-Datenbank im Datenverzeichnis.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
