import { useCallback, useEffect, useRef, useState } from "react";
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
  night_enabled: false,
  night_sensitivity: 0.005,
  night_cooldown_seconds: 30,
  motion_zones: [],
};

const STATE_TONES = {
  online: "ok",
  connecting: "warn",
  offline: "danger",
  error: "danger",
  disabled: "neutral",
  inactive: "neutral",
};

function clamp01(value) {
  return Math.max(0, Math.min(1, value));
}

function zoneFromPoints(start, end) {
  const x = Math.min(start.x, end.x);
  const y = Math.min(start.y, end.y);
  const w = Math.abs(end.x - start.x);
  const h = Math.abs(end.y - start.y);
  return {
    x: Math.round(clamp01(x) * 1000) / 1000,
    y: Math.round(clamp01(y) * 1000) / 1000,
    w: Math.round(clamp01(w) * 1000) / 1000,
    h: Math.round(clamp01(h) * 1000) / 1000,
  };
}

function ZonesModal({ camera, onClose, onSaved }) {
  const [zones, setZones] = useState(
    (camera.motion_zones || []).map((zone) => ({ ...zone }))
  );
  const [drag, setDrag] = useState(null);
  const [imgLoaded, setImgLoaded] = useState(false);
  const [aspect, setAspect] = useState(16 / 9);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const stageRef = useRef(null);
  const online = camera.enabled && camera.status?.state === "online";

  function pointFromEvent(event) {
    const rect = stageRef.current.getBoundingClientRect();
    return {
      x: clamp01((event.clientX - rect.left) / rect.width),
      y: clamp01((event.clientY - rect.top) / rect.height),
    };
  }

  function onPointerDown(event) {
    if (!imgLoaded || event.button > 0) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    const point = pointFromEvent(event);
    setDrag({ start: point, end: point });
    event.preventDefault();
  }

  function onPointerMove(event) {
    if (!drag) return;
    event.preventDefault();
    setDrag((prev) => (prev ? { ...prev, end: pointFromEvent(event) } : prev));
  }

  function onPointerUp(event) {
    if (!drag) return;
    const zone = zoneFromPoints(drag.start, drag.end);
    setDrag(null);
    if (zone.w >= 0.02 && zone.h >= 0.02) {
      setZones((prev) => [...prev, zone].slice(0, 20));
    }
    event.preventDefault();
  }

  function removeZone(index) {
    setZones((prev) => prev.filter((_, i) => i !== index));
  }

  async function save() {
    setSaving(true);
    setError("");
    try {
      const updated = await api(`/api/cameras/${camera.id}`, {
        method: "PATCH",
        body: { motion_zones: zones },
      });
      onSaved?.(updated);
      onClose();
    } catch (err) {
      setError(err.message || "Zonen konnten nicht gespeichert werden");
    } finally {
      setSaving(false);
    }
  }

  const draft = drag ? zoneFromPoints(drag.start, drag.end) : null;

  return (
    <Modal
      title="Bewegungszonen"
      subtitle={`${camera.name} – nur Bewegungen innerhalb der markierten Bereiche lösen Ereignisse aus`}
      onClose={onClose}
      wide
    >
      {error ? <div className="banner banner-danger">{error}</div> : null}
      <div className="zone-editor-grid">
        <div>
          <div
            className="zone-stage"
            ref={stageRef}
            style={{ aspectRatio: String(aspect) }}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={() => setDrag(null)}
          >
            {online ? (
              <img
                key={camera.id}
                src={`${camera.snapshot_url}?t=${Date.now()}`}
                alt={`Livebild ${camera.name}`}
                draggable={false}
                onLoad={(e) => {
                  setImgLoaded(true);
                  const { naturalWidth, naturalHeight } = e.currentTarget;
                  if (naturalWidth > 0 && naturalHeight > 0) {
                    setAspect(naturalWidth / naturalHeight);
                  }
                }}
                onError={() => setImgLoaded(false)}
              />
            ) : (
              <div className="zone-offline">
                📷 Kamera ist offline – bitte zuerst aktivieren und verbinden, dann Zonen
                einzeichnen.
              </div>
            )}
            {imgLoaded ? (
              <div className="zone-overlay">
                {zones.map((zone, index) => (
                  <div
                    key={`${zone.x}-${zone.y}-${index}`}
                    className="zone-rect"
                    style={{
                      left: `${zone.x * 100}%`,
                      top: `${zone.y * 100}%`,
                      width: `${zone.w * 100}%`,
                      height: `${zone.h * 100}%`,
                    }}
                  >
                    <span className="zone-label">{index + 1}</span>
                  </div>
                ))}
                {draft ? (
                  <div
                    className="zone-rect draft"
                    style={{
                      left: `${draft.x * 100}%`,
                      top: `${draft.y * 100}%`,
                      width: `${draft.w * 100}%`,
                      height: `${draft.h * 100}%`,
                    }}
                  />
                ) : null}
              </div>
            ) : null}
          </div>
          <p className="muted small zone-hint">
            Mit gedrückter Maustaste (oder Finger) ein Rechteck aufziehen – z. B. den Boden
            oder die Futterstelle. Alles außerhalb (z. B. Himmel, Straße, wackelnde Äste)
            wird ignoriert. Ohne Zonen gilt die gesamte Bildfläche.
          </p>
        </div>
        <div className="zone-side">
          <div className="zone-side-head">
            <strong>Zonen ({zones.length})</strong>
          </div>
          {zones.length === 0 ? (
            <div className="muted small">
              Keine Zonen markiert – es wird die gesamte Fläche überwacht.
            </div>
          ) : (
            <ul className="zone-list">
              {zones.map((zone, index) => (
                <li key={`${zone.x}-${zone.y}-${index}`}>
                  <span>
                    <strong>Zone {index + 1}</strong>
                    <span className="muted small">
                      x {(zone.x * 100).toFixed(0)} %, y {(zone.y * 100).toFixed(0)} %,{" "}
                      {(zone.w * 100).toFixed(0)} × {(zone.h * 100).toFixed(0)} %
                    </span>
                  </span>
                  <button
                    className="btn ghost small"
                    onClick={() => removeZone(index)}
                    aria-label={`Zone ${index + 1} entfernen`}
                  >
                    ✕
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="button-row">
            <button className="btn ghost" onClick={onClose} disabled={saving}>
              Abbrechen
            </button>
            <button className="btn primary" onClick={save} disabled={saving}>
              {saving ? "Speichere …" : "Zonen speichern"}
            </button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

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
  const [zoneCamera, setZoneCamera] = useState(null);

  const load = useCallback(async () => {
    try {
      const data = await api("/api/cameras");
      setCameras(data.items || []);
      setError("");
      setZoneCamera((current) => {
        if (!current) return current;
        const updated = (data.items || []).find((cam) => cam.id === current.id);
        return updated || current;
      });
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
    setForm({ ...EMPTY_FORM, motion_zones: [] });
    setFormError("");
    setTestResult(null);
    setEditing("new");
  }

  function openEdit(camera) {
    const nightEnabled =
      camera.night_sensitivity !== null && camera.night_sensitivity !== undefined
        ? true
        : camera.night_cooldown_seconds !== null &&
          camera.night_cooldown_seconds !== undefined;
    setForm({
      name: camera.name || "",
      location: camera.location || "",
      rtsp_url: camera.rtsp_url || "",
      enabled: Boolean(camera.enabled),
      motion_sensitivity: Number(camera.motion_sensitivity || 0.0015),
      cooldown_seconds: Number(camera.cooldown_seconds ?? 20),
      night_enabled: nightEnabled,
      night_sensitivity: Number(
        camera.night_sensitivity ?? camera.motion_sensitivity ?? 0.0015
      ),
      night_cooldown_seconds: Number(
        camera.night_cooldown_seconds ?? camera.cooldown_seconds ?? 20
      ),
      motion_zones: camera.motion_zones || [],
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
      night_sensitivity: form.night_enabled
        ? Number(form.night_sensitivity)
        : null,
      night_cooldown_seconds: form.night_enabled
        ? Math.max(0, Number(form.night_cooldown_seconds) || 0)
        : null,
      motion_zones: form.motion_zones || [],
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
            const zones = camera.motion_zones || [];
            return (
              <div className="camera-card" key={camera.id}>
                <div className="camera-thumb">
                  {camera.enabled && state === "online" ? (
                    <img
                      key={`${camera.id}-${tick}`}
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
                      {state === "online" && camera.status?.night ? " · Nacht" : ""}
                    </span>
                  </div>
                  <code className="url-code" title={camera.rtsp_url}>
                    {maskRtspUrl(camera.rtsp_url)}
                  </code>
                  <div className="camera-meta">
                    <span>Empfindlichkeit {(camera.motion_sensitivity * 100).toFixed(2)} %</span>
                    <span>Cooldown {camera.cooldown_seconds} s</span>
                    {camera.night_sensitivity !== null &&
                    camera.night_sensitivity !== undefined ? (
                      <span>
                        Nacht {(Number(camera.night_sensitivity) * 100).toFixed(2)} % ·{" "}
                        {camera.night_cooldown_seconds ?? camera.cooldown_seconds} s
                      </span>
                    ) : null}
                    <span>
                      {zones.length > 0 ? `${zones.length} Bewegungszone${zones.length === 1 ? "" : "n"}` : "volle Fläche"}
                    </span>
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
                    <button className="btn ghost small" onClick={() => setZoneCamera(camera)}>
                      Zonen
                    </button>
                    <button
                      className="btn ghost small"
                      onClick={() => testExisting(camera)}
                      disabled={cardTest?.pending}
                    >
                      Testen
                    </button>
                    <button className="btn ghost small" onClick={() => setTick((tick + 1) % 100000)}>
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
                <span>Bewegungsempfindlichkeit (Tag)</span>
                <strong>{(Number(form.motion_sensitivity) * 100).toFixed(2)} % der überwachten Fläche</strong>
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
            <label className="check-line">
              <input
                type="checkbox"
                checked={form.night_enabled}
                onChange={(e) => updateField("night_enabled", e.target.checked)}
              />
              Eigenes Tag/Nacht-Profil (IR-/Nachtbilder automatisch erkennen)
            </label>
            {form.night_enabled ? (
              <>
                <label className="field">
                  <span>Empfindlichkeit Nacht (%)</span>
                  <input
                    type="number"
                    min="0.005"
                    max="100"
                    step="0.05"
                    value={Math.round(Number(form.night_sensitivity) * 10000) / 100}
                    onChange={(e) =>
                      updateField("night_sensitivity", Number(e.target.value) / 100)
                    }
                  />
                  <small className="muted">
                    Anteil der überwachten Fläche; für Nachtrauschen oft höher als tagsüber.
                  </small>
                </label>
                <label className="field">
                  <span>Cooldown Nacht (Sekunden)</span>
                  <input
                    type="number"
                    min="0"
                    max="3600"
                    value={form.night_cooldown_seconds}
                    onChange={(e) =>
                      updateField("night_cooldown_seconds", Number(e.target.value))
                    }
                  />
                </label>
              </>
            ) : null}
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
            <div className="field full">
              <span className="muted small">
                Bewegungszonen: {(form.motion_zones || []).length > 0
                  ? `${form.motion_zones.length} Zone(n) aktiv`
                  : "gesamte Bildfläche"}{" "}
                – nach dem Speichern über die Karte „Zonen“ einzeichnen.
              </span>
            </div>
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

      {zoneCamera ? (
        <ZonesModal
          camera={zoneCamera}
          onClose={() => setZoneCamera(null)}
          onSaved={() => {
            load();
            onChanged?.();
          }}
        />
      ) : null}
    </div>
  );
}
