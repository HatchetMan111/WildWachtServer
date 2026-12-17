import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { CAMERA_STATE_LABELS, formatRelative } from "../format.js";
import { EmptyState, ErrorBox, Modal, Spinner } from "./ui.jsx";

const STATE_TONES = {
  online: "ok",
  connecting: "warn",
  offline: "danger",
  error: "danger",
  disabled: "neutral",
  inactive: "neutral",
};

export default function Live({ onNavigate }) {
  const [cameras, setCameras] = useState(null);
  const [error, setError] = useState("");
  const [streamKey, setStreamKey] = useState(1);
  const [broken, setBroken] = useState({});
  const [zoom, setZoom] = useState(null);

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

  if (!cameras && !error) return <Spinner label="Lade Kameras …" />;
  const items = cameras || [];
  const active = items.filter((cam) => cam.enabled);

  return (
    <div className="stack">
      <ErrorBox message={error} onRetry={load} />
      {items.length === 0 ? (
        <EmptyState
          icon="📷"
          title="Noch keine Kamera verbunden"
          text="Pflege eine RTSP-URL ein (z. B. rtsp://benutzer:passwort@192.168.1.50:554/stream1), um hier das Livebild zu sehen."
          action={
            <button className="btn primary" onClick={() => onNavigate("cameras")}>
              Kamera hinzufügen
            </button>
          }
        />
      ) : (
        <>
          <div className="live-toolbar">
            <div className="muted small">
              {active.length} aktive Kamera{active.length === 1 ? "" : "n"} · Livebild per MJPEG
              (max. ~5 Bilder/s) · Streams laufen im Hintergrund weiter
            </div>
            <button
              className="btn ghost small"
              onClick={() => {
                setBroken({});
                setStreamKey((key) => key + 1);
              }}
            >
              ⟳ Streams neu verbinden
            </button>
          </div>
          <div className="live-grid">
            {items.map((camera) => {
              const state = camera.status?.state || "offline";
              const isBroken = broken[camera.id];
              return (
                <div className="live-tile" key={camera.id}>
                  <div className="live-image-wrap">
                    {camera.enabled && state === "online" && !isBroken ? (
                      <img
                        key={`${camera.id}-${streamKey}`}
                        src={`${camera.stream_url}?t=${streamKey}`}
                        alt={`Livebild ${camera.name}`}
                        onError={() => setBroken((prev) => ({ ...prev, [camera.id]: true }))}
                      />
                    ) : (
                      <div className="live-placeholder">
                        <span>{camera.enabled ? "📡" : "⏸"}</span>
                        <strong>
                          {camera.enabled
                            ? state === "connecting"
                              ? "Verbinde mit Stream …"
                              : "Kein Livebild"
                            : "Kamera deaktiviert"}
                        </strong>
                        {camera.status?.last_error ? (
                          <small>{camera.status.last_error}</small>
                        ) : null}
                      </div>
                    )}
                    <span className={`live-badge state-${STATE_TONES[state] || "neutral"}`}>
                      <span className="status-dot" />
                      {CAMERA_STATE_LABELS[state] || state}
                    </span>
                    <button className="live-zoom" onClick={() => setZoom(camera)} title="Großansicht">
                      ⤢
                    </button>
                  </div>
                  <div className="live-meta">
                    <div>
                      <div className="live-name">{camera.name}</div>
                      <div className="muted small">
                        {camera.location || "ohne Ort"} · letztes Bild{" "}
                        {formatRelative(camera.status?.last_frame_at)}
                      </div>
                    </div>
                    <div className="live-fps muted small">
                      {state === "online" ? `${camera.status?.fps ?? 0} fps` : "–"}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}

      {zoom ? (
        <Modal
          title={zoom.name}
          subtitle={`${zoom.location || "ohne Ort"} · Live`}
          onClose={() => setZoom(null)}
          wide
        >
          <div className="zoom-image">
            <img
              key={`zoom-${zoom.id}-${streamKey}`}
              src={`${zoom.stream_url}?t=${streamKey}`}
              alt={`Livebild ${zoom.name}`}
              onError={() => setZoom(null)}
            />
          </div>
          <div className="muted small" style={{ marginTop: 10 }}>
            Schließen mit Esc oder Klick außerhalb · Status:{" "}
            {CAMERA_STATE_LABELS[zoom.status?.state] || zoom.status?.state}
            {zoom.status?.last_error ? ` · ${zoom.status.last_error}` : ""}
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
