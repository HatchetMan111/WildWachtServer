import { formatDateTime, formatPercent, formatRelative, dayLabel, dayShort, AI_STATE_LABELS, aiBackendLabel } from "../format.js";
import { ConfidenceBar, ErrorBox, Spinner } from "./ui.jsx";

export default function Overview({ overview, error, onReload, onNavigate }) {
  if (!overview && !error) {
    return <Spinner label="Lade Übersicht …" />;
  }
  const data = overview || {
    cameras_total: 0,
    cameras_online: 0,
    events_total: 0,
    events_today: 0,
    species_today: 0,
    unreviewed: 0,
    recent_events: [],
    top_species: [],
    daily: [],
    ai: null,
    cameras: [],
  };
  const maxDaily = Math.max(1, ...data.daily.map((d) => d.count));
  const maxSpecies = Math.max(1, ...data.top_species.map((s) => s.count));
  const ai = data.ai;
  const hasCameras = data.cameras_total > 0;

  return (
    <div className="stack">
      <ErrorBox message={error} onRetry={onReload} />

      {ai && ai.state === "error" ? (
        <div className="banner banner-danger">
          <span>
            KI-Modell nicht verfügbar: {ai.message || "unbekannter Fehler"}. Ereignisse werden
            gespeichert, aber nicht klassifiziert.
          </span>
          <button className="btn ghost small" onClick={() => onNavigate("settings")}>
            Zu den Einstellungen
          </button>
        </div>
      ) : null}
      {ai && ai.state === "loading" ? (
        <div className="banner banner-info">
          <span>KI-Modell wird geladen … der erste Start lädt die Modellgewichte herunter.</span>
        </div>
      ) : null}
      {ai && !ai.enabled ? (
        <div className="banner banner-warn">
          <span>KI ist deaktiviert – Ereignisse werden ohne Artbestimmung aufgezeichnet.</span>
        </div>
      ) : null}

      <section className="stat-grid">
        <button className="stat-card" onClick={() => onNavigate("live")}>
          <div className="stat-icon">▣</div>
          <div>
            <div className="stat-value">
              {data.cameras_online}
              <span className="stat-sub-value"> / {data.cameras_total}</span>
            </div>
            <div className="stat-label">Kameras online</div>
          </div>
        </button>
        <button className="stat-card" onClick={() => onNavigate("events")}>
          <div className="stat-icon">≣</div>
          <div>
            <div className="stat-value">{data.events_today}</div>
            <div className="stat-label">Ereignisse heute · {data.events_total} gesamt</div>
          </div>
        </button>
        <button className="stat-card" onClick={() => onNavigate("species")}>
          <div className="stat-icon">◈</div>
          <div>
            <div className="stat-value">{data.species_today}</div>
            <div className="stat-label">Arten heute</div>
          </div>
        </button>
        <button className="stat-card" onClick={() => onNavigate("events")}>
          <div className="stat-icon">◉</div>
          <div>
            <div className="stat-value">{data.unreviewed}</div>
            <div className="stat-label">Ungeprüfte Ereignisse</div>
          </div>
        </button>
      </section>

      {!hasCameras ? (
        <div className="panel welcome-panel">
          <div className="welcome-icon">🦌</div>
          <div>
            <h2>Noch keine Kamera eingerichtet</h2>
            <p className="muted">
              Pflege deine erste RTSP-Kamera ein – WildWacht zeichnet Bewegungen auf, erkennt
              deutsche Wildtiere per KI und zeigt alles im Browser.
            </p>
            <button className="btn primary" onClick={() => onNavigate("cameras")}>
              Erste Kamera einrichten
            </button>
          </div>
        </div>
      ) : null}

      <div className="overview-grid">
        <div className="stack">
          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Letzte Beobachtungen</h2>
                <p className="muted small">Aktuelle Ereignisse aller Kameras</p>
              </div>
              <button className="btn ghost small" onClick={() => onNavigate("events")}>
                Alle ansehen →
              </button>
            </div>
            {data.recent_events.length === 0 ? (
              <div className="empty-inline">
                Noch keine Ereignisse – WildWacht wartet auf Bewegung vor den Kameras.
              </div>
            ) : (
              <div className="recent-grid">
                {data.recent_events.map((event) => (
                  <button
                    key={event.id}
                    className="recent-card"
                    onClick={() => onNavigate("events")}
                    title="Zu den Ereignissen"
                  >
                    <div className="recent-thumb">
                      {event.snapshot ? (
                        <img
                          src={`${event.snapshot_url}?t=${event.id}`}
                          alt={event.species_de || "Ereignis"}
                          loading="lazy"
                        />
                      ) : (
                        <span className="thumb-placeholder">🦌</span>
                      )}
                      <span className={`thumb-badge cat-${event.category}`}>
                        {event.species_de || event.category_label || "Unbekannt"}
                      </span>
                    </div>
                    <div className="recent-body">
                      <div className="recent-name">{event.species_de || event.category_label}</div>
                      <div className="muted small">
                        {event.camera_name} · {formatRelative(event.started_at)}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Aktivität der letzten 7 Tage</h2>
                <p className="muted small">Ereignisse pro Tag (ohne Fehlalarme)</p>
              </div>
            </div>
            <div className="chart-bars">
              {data.daily.map((day) => (
                <div className="bar-col" key={day.date} title={`${dayShort(day.date)}: ${day.count} Ereignisse`}>
                  <div className="bar-value">{day.count || ""}</div>
                  <div className="bar-track">
                    <div
                      className="bar-fill"
                      style={{ height: `${Math.max(day.count ? 8 : 0, (day.count / maxDaily) * 100)}%` }}
                    />
                  </div>
                  <div className="bar-label">{dayLabel(day.date)}</div>
                  <div className="bar-date">{dayShort(day.date)}</div>
                </div>
              ))}
            </div>
          </div>
        </div>

        <div className="stack">
          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Top-Arten</h2>
                <p className="muted small">Häufigste bestimmte Tierarten</p>
              </div>
              <button className="btn ghost small" onClick={() => onNavigate("species")}>
                Alle →
              </button>
            </div>
            {data.top_species.length === 0 ? (
              <div className="empty-inline">Noch keine bestimmten Arten.</div>
            ) : (
              <div className="top-species">
                {data.top_species.map((item) => (
                  <div className="top-species-row" key={`${item.species_de}-${item.category}`}>
                    <div className="top-species-name">
                      <span>{item.species_de}</span>
                      <span className="muted small">{item.count}×</span>
                    </div>
                    <div className="species-bar-track">
                      <div
                        className="species-bar-fill"
                        style={{ width: `${(item.count / maxSpecies) * 100}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>Kameras</h2>
                <p className="muted small">Status der RTSP-Streams</p>
              </div>
              <button className="btn ghost small" onClick={() => onNavigate("cameras")}>
                Verwalten →
              </button>
            </div>
            {data.cameras.length === 0 ? (
              <div className="empty-inline">Keine Kamera konfiguriert.</div>
            ) : (
              <div className="cam-list">
                {data.cameras.map((camera) => (
                  <div className="cam-row" key={camera.id}>
                    <span className={`dot ${camera.status.state === "online" ? "ok" : camera.status.state === "connecting" ? "warn" : "danger"}`} />
                    <div className="cam-row-main">
                      <div>{camera.name}</div>
                      <div className="muted small">
                        {camera.location || "ohne Ort"}
                        {camera.status.last_frame_at ? ` · Bild ${formatRelative(camera.status.last_frame_at)}` : ""}
                      </div>
                    </div>
                    <span className="muted small">
                      {camera.status.state === "online" ? `${camera.status.fps} fps` : ""}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2>KI-Status</h2>
                <p className="muted small">SpeciesNet mit Geofencing</p>
              </div>
            </div>
            {ai ? (
              <div className="kv-list">
                <div><span className="muted">Zustand</span><span>{AI_STATE_LABELS[ai.state] || ai.state}</span></div>
                <div><span className="muted">Backend</span><span>{aiBackendLabel(ai.backend)}</span></div>
                <div><span className="muted">Land</span><span>{ai.country}</span></div>
                {ai.loaded_at ? <div><span className="muted">Geladen</span><span>{formatDateTime(ai.loaded_at)}</span></div> : null}
                {ai.message ? <div className="kv-note">{ai.message}</div> : null}
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
