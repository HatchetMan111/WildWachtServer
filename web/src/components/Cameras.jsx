import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { CAMERA_STATE_LABELS, formatRelative, maskRtspUrl } from "../format.js";
import { EmptyState, ErrorBox, Modal, Spinner, StatusPill } from "./ui.jsx";

const EMPTY_FORM = {
  name: "",
  location: "",
  rtsp_url: "",
  enabled: true,
  motion_sensitivity: 0.0015,
  cooldown_seconds: 20,
};

const STATE_TONES = {
  online: "ok",
  connecting: "warn",
  offline: "danger",
  error: "danger",
  disabled: "neutral",
  inactive: "neutral",
};

export default function Cameras({ onNavigate, onChanged }) {
  const [cameras, setCameras] = useState(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState("");
  const [busy, setBusy] = useState(false);
  const [testResult, setTestResult] = useState(null);
  const [testing, setTesting] = useState(false);
  const [cardTests, setCardTests] = useState({});
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    try {
      const data = await api("/api/cameras");
      setCameras(data.items || []);
      setError("");
    } catch (err) {
      setError(err.message || "Kameras konnten nicht geladen werden");
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 7000);
    return () => clearInterval(timer);
  }, [load]);

  function openNew() {
    setForm({ ...EMPTY_FORM });
    setFormError("");
    setTestResult(null);
    setEditing("new");
  }

  function openEdit(camera) {
    setForm({
      name: camera.name || "",
      location: camera.location || "",
      rtsp_url: camera.rtsp_url || "",
      enabled: Boolean(camera.enabled),
      motion_sensitivity: Number(camera.motion_sensitivity || 0.0015),
      cooldown_seconds: Number(camera.cooldown_seconds ?? 20),
    });
    setFormError("");
    setTestResult(null);
    setEditing(camera);
  }

  function closeModal() {
    if (busy) return;
    setEditing(null);
    setFormError("");
    setTestResult(null);
  }

  function updateField(key, value) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function handleTest() {
    if (!form.rtsp_url.trim()) {
      setTestResult({ ok: false, message: "Bitte zuerst eine RTSP-URL eingeben." });
      return;
    }
    setTesting(true);
    setTestResult(null);
    try {
      const result = await api("/api/cameras/test", {
        method: "POST",
        body: { rtsp_url: form.rtsp_url.trim() },
      });
      setTestResult(result);
    } catch (err) {
      setTestResult({ ok: false, message: err.message || "Test fehlgeschlagen" });
    } finally {
      setTesting(false);
    }
  }

  async function handleSave() {
    if (!form.name.trim()) {
      setFormError("Bitte einen Namen vergeben.");
      return;
    }
    if (!form.rtsp_url.trim()) {
      setFormError("Bitte eine RTSP-URL eingeben.");
      return;
    }
    setBusy(true);
    setFormError("");
    const payload = {
      name: form.name.trim(),
      location: form.location.trim(),
      rtsp_url: form.rtsp_url.trim(),
      enabled: Boolean(form.enabled),
      motion_sensitivity: Number(form.motion_sensitivity),
      cooldown_seconds: Math.max(0, Number(form.cooldown_seconds) || 0),
    };
    try {
      if (editing === "new") {
        await api("/api/cameras", { method: "POST", body: payload });
      } else if (editing && editing.id) {
        await api(`/api/cameras/${editing.id}`, { method: "PATCH", body: payload });
      }
      await load();
      onChanged?.();
      setEditing(null);
    } catch (err) {
      setFormError(err.message || "Speichern fehlgeschlagen");
    } finally {
      setBusy(false);
    }
  }

  async function removeCamera(camera) {
    if (
      !window.confirm(
        `Kamera „${camera.name}“ wirklich löschen? Bereits aufgezeichnete Ereignisse bleiben erhalten.`
      )
    ) {
      return;
    }
    try {
      await api(`/api/cameras/${camera.id}`, { method: "DELETE" });
      await load();
      onChanged?.();
    } catch (err) {
      setError(err.message || "Löschen fehlgeschlagen");
    }
  }

  async function testExisting(camera) {
    setCardTests((prev) => ({ ...prev, [camera.id]: { pending: true } }));
    try {
      const result = await api(`/api/cameras/${camera.id}/test`, { method: "POST" });
      setCardTests((prev) => ({ ...prev, [camera.id]: result }));
    } catch (err) {
      setCardTests((prev) => ({
        ...prev,
        [camera.id]: { ok: false, message: err.message || "Test fehlgeschlagen" },
      }));
    }
  }

  if (!cameras && !error) return <Spinner label="Lade Kameras …" />;
  const items = cameras || [];

  return (
    <div className="stack">
      <ErrorBox message={error} onRetry={load} />

      <div className="panel-head standalone">
        <div>
          <h2>RTSP-Kameras</h2>
          <p className="muted small">
            Jede Kamera wird als eigener Stream gelesen, per Bewegungsmelder überwacht und bei
            Bewegung aufgenommen.
          </p>
        </div>
        <button className="btn primary" onClick={openNew}>
          + Neue Kamera
        </button>
      </div>

      {items.length === 0 ? (
        <EmptyState
          icon="📷"
          title="Noch keine Kamera eingerichtet"
          text="Gib die RTSP-URL deiner Wildkamera oder IP-Kamera ein – z. B. rtsp://benutzer:passwort@192.168.1.50:554/stream1. Substreams sind für die KI meist ausreichend und sparen CPU."
          action={
            <button className="btn primary" onClick={openNew}>
              Erste Kamera hinzufügen
            </button>
          }
        />
      ) : (
        <div className="camera-grid">
          {items.map((camera) => {
            const state = camera.status?.state || "offline";
            const cardTest = cardTests[camera.id];
            return (
              <div className="camera-card" key={camera.id}>
                <div className="camera-thumb">
                  {camera.enabled && state === "online" ? (
                    <img
                      key={tick}
                      src={`${camera.snapshot_url}?t=${tick}`}
                      alt={`Kamera ${camera.name}`}
                      onError={(e) => {
                        e.currentTarget.style.display = "none";
                      }}
                    />
                  ) : null}
                  <span className="camera-thumb-placeholder">📷</span>
                  <StatusPill
                    state={state}
                    labels={CAMERA_STATE_LABELS}
                    toneMap={STATE_TONES}
                  />
                </div>
                <div className="camera-body">
                  <div className="camera-title-row">
                    <div>
                      <h3>{camera.name}</h3>
                      <div className="muted small">{camera.location || "ohne Ort"}</div>
                    </div>
                    <span className="muted small">
                      {state === "online" ? `${camera.status?.fps ?? 0} fps` : ""}
                    </span>
                  </div>
                  <code className="url-code" title={camera.rtsp_url}>
                    {maskRtspUrl(camera.rtsp_url)}
                  </code>
                  <div className="camera-meta">
                    <span>Empfindlichkeit {(camera.motion_sensitivity * 100).toFixed(2)} %</span>
                    <span>Cooldown {camera.cooldown_seconds} s</span>
                    <span>Bild {formatRelative(camera.status?.last_frame_at)}</span>
                    {camera.status?.last_error ? (
                      <span className="danger-text">{camera.status.last_error}</span>
                    ) : null}
                  </div>
                  {cardTest ? (
                    <div className={`test-result ${cardTest.pending ? "pending" : cardTest.ok ? "ok" : "fail"}`}>
                      {cardTest.pending
                        ? "Teste Verbindung …"
                        : cardTest.ok
                          ? `${cardTest.message} (${cardTest.width}×${cardTest.height})`
                          : cardTest.message}
                    </div>
                  ) : null}
                  <div className="button-row">
                    <button className="btn ghost small" onClick={() => openEdit(camera)}>
                      Bearbeiten
                    </button>
                    <button
                      className="btn ghost small"
                      onClick={() => testExisting(camera)}
                      disabled={cardTest?.pending}
                    >
                      Testen
                    </button>
                    <button className="btn ghost small" onClick={() => setTick((t) => t + 1)}>
                      Bild neu laden
                    </button>
                    <button className="btn danger small" onClick={() => removeCamera(camera)}>
                      Löschen
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {editing ? (
        <Modal
          title={editing === "new" ? "Neue Kamera" : `Kamera bearbeiten`}
          subtitle="RTSP-Stream einpflegen – Frigate oder andere NVR-Software ist nicht nötig"
          onClose={closeModal}
        >
          {formError ? <div className="banner banner-danger">{formError}</div> : null}
          <div className="form-grid">
            <label className="field">
              <span>Name *</span>
              <input
                type="text"
                value={form.name}
                maxLength={80}
                placeholder="z. B. Gartentor / Futterstelle"
                onChange={(e) => updateField("name", e.target.value)}
              />
            </label>
            <label className="field">
              <span>Ort / Notiz</span>
              <input
                type="text"
                value={form.location}
                maxLength={120}
                placeholder="z. B. hinten am Teich"
                onChange={(e) => updateField("location", e.target.value)}
              />
            </label>
            <label className="field full">
              <span>RTSP-URL *</span>
              <input
                type="text"
                value={form.rtsp_url}
                maxLength={1000}
                spellCheck={false}
                placeholder="rtsp://benutzer:passwort@192.168.1.50:554/stream1"
                onChange={(e) => updateField("rtsp_url", e.target.value)}
              />
              <small className="muted">
                Zugangsdaten stehen in der URL. Tipp: Substream (niedrigere Auflösung) reicht für
                die KI und spart CPU; bei thingino z. B. <code>rtsp://IP:554/</code> oder Kanalpfad.
              </small>
            </label>
            <div className="field full">
              <div className="field-head">
                <span>Bewegungsempfindlichkeit</span>
                <strong>{(Number(form.motion_sensitivity) * 100).toFixed(2)} % der Bildfläche</strong>
              </div>
              <input
                type="range"
                min="0.0003"
                max="0.01"
                step="0.0001"
                value={form.motion_sensitivity}
                onChange={(e) => updateField("motion_sensitivity", Number(e.target.value))}
              />
              <small className="muted">
                Kleiner = empfindlicher. Standard 0,15 % (0,0015) – gut für Gärten und Futterstellen;
                bei viel Wind/Blättern höher stellen.
              </small>
            </div>
            <label className="field">
              <span>Cooldown (Sekunden)</span>
              <input
                type="number"
                min="0"
                max="3600"
                value={form.cooldown_seconds}
                onChange={(e) => updateField("cooldown_seconds", Number(e.target.value))}
              />
              <small className="muted">Mindestabstand zwischen zwei Ereignissen derselben Kamera.</small>
            </label>
            <label className="check-line modal-check">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(e) => updateField("enabled", e.target.checked)}
              />
              Kamera aktiv – Stream aufnehmen und Bewegungen erkennen
            </label>
          </div>

          {testResult ? (
            <div className={`test-result big ${testing ? "pending" : testResult.ok ? "ok" : "fail"}`}>
              {testResult.ok
                ? `✓ ${testResult.message} – ${testResult.width}×${testResult.height}`
                : `✕ ${testResult.message}`}
            </div>
          ) : null}

          <div className="modal-actions">
            <button className="btn ghost" onClick={handleTest} disabled={testing || busy}>
              {testing ? "Teste …" : "Verbindung testen"}
            </button>
            <div className="spacer" />
            <button className="btn ghost" onClick={closeModal} disabled={busy}>
              Abbrechen
            </button>
            <button className="btn primary" onClick={handleSave} disabled={busy || testing}>
              {busy ? "Speichere …" : editing === "new" ? "Kamera anlegen" : "Änderungen speichern"}
            </button>
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
