import { useEffect, useMemo, useState } from "react";
import { api, qs } from "../api.js";
import {
  AI_STATUS_LABELS,
  CATEGORY_LABELS,
  formatDateTime,
  formatPercent,
} from "../format.js";
import { Badge, ConfidenceBar, EmptyState, ErrorBox, Modal, Spinner } from "./ui.jsx";

const PAGE_SIZE = 48;

function periodSince(period) {
  if (period === "all") return "";
  const days = period === "today" ? 0 : Number(period);
  const date = new Date();
  date.setHours(0, 0, 0, 0);
  date.setDate(date.getDate() - days);
  return date.toISOString().replace(/\.\d{3}Z$/, "Z");
}

function buildParams(filters, offset, limit) {
  return {
    camera_id: filters.camera_id || undefined,
    category: filters.category || undefined,
    species: filters.species || undefined,
    reviewed: filters.unreviewed ? "false" : undefined,
    q: filters.q.trim() || undefined,
    since: periodSince(filters.period) || undefined,
    limit,
    offset,
  };
}

function notifyStatusText(event) {
  if (!event.notified) return "ausstehend";
  const parts = String(event.notify_info || "")
    .split(";")
    .map((part) => part.trim())
    .filter(Boolean);
  if (!parts.length) return "keine Kanäle aktiv";
  return parts
    .map((part) => {
      if (part === "gefiltert") return "gefiltert – nicht gesendet";
      if (part === "kein Kanal konfiguriert") return "kein Kanal konfiguriert";
      if (part.endsWith(":ok")) return `${part.slice(0, -3)} ✓`;
      return part;
    })
    .join(" · ");
}

function EventDetail({ event, onClose, onChanged, onDeleted }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [frameIndex, setFrameIndex] = useState(event.clip_url ? -1 : 0);
  const [showBbox, setShowBbox] = useState(true);
  const [notifyBusy, setNotifyBusy] = useState(false);
  const [notifyMessage, setNotifyMessage] = useState("");
  const [showCorrect, setShowCorrect] = useState(false);
  const [options, setOptions] = useState([]);
  const [optionsError, setOptionsError] = useState("");
  const [correction, setCorrection] = useState({
    category: event.category || "animal",
    species_de: event.species_de || "",
    species_en: event.species_en || "",
    scientific_name: event.scientific_name || "",
  });

  useEffect(() => {
    setFrameIndex(event.clip_url ? -1 : 0);
    setShowCorrect(false);
    setShowBbox(true);
    setNotifyMessage("");
    setCorrection({
      category: event.category || "animal",
      species_de: event.species_de || "",
      species_en: event.species_en || "",
      scientific_name: event.scientific_name || "",
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [event.id]);

  useEffect(() => {
    if (!showCorrect || options.length > 0) return;
    let cancelled = false;
    api("/api/species/options")
      .then((data) => {
        if (!cancelled) setOptions(data.items || []);
      })
      .catch((err) => {
        if (!cancelled) setOptionsError(err.message || "Artenliste nicht verfügbar");
      });
    return () => {
      cancelled = true;
    };
  }, [showCorrect, options.length]);

  async function patch(body) {
    setBusy(true);
    setError("");
    try {
      const updated = await api(`/api/events/${event.id}`, { method: "PATCH", body });
      onChanged(updated);
      return updated;
    } catch (err) {
      setError(err.message || "Aktion fehlgeschlagen");
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function saveCorrection() {
    if (!correction.species_de.trim() && correction.category === "animal") {
      setError("Bitte eine Tierart eingeben oder auswählen.");
      return;
    }
    const updated = await patch({
      ...correction,
      reviewed: true,
      false_positive: false,
      manual_override: true,
    });
    if (updated) setShowCorrect(false);
  }

  function applyOption(index) {
    const opt = options[Number(index)];
    if (!opt) return;
    setCorrection({
      category: opt.category || "animal",
      species_de: opt.species_de || "",
      species_en: opt.species_en || "",
      scientific_name: opt.scientific_name || "",
    });
  }

  async function remove() {
    if (!window.confirm(`Ereignis #${event.id} wirklich löschen?`)) return;
    setBusy(true);
    setError("");
    try {
      await api(`/api/events/${event.id}`, { method: "DELETE" });
      onDeleted(event.id);
    } catch (err) {
      setError(err.message || "Löschen fehlgeschlagen");
      setBusy(false);
    }
  }

  async function resendNotify() {
    setNotifyBusy(true);
    setError("");
    setNotifyMessage("");
    try {
      const data = await api(`/api/events/${event.id}/notify`, { method: "POST" });
      if (data.event) onChanged(data.event);
      const parts = data.results || [];
      setNotifyMessage(
        data.ok
          ? `Benachrichtigung gesendet: ${parts.join(", ")}`
          : `Benachrichtigung mit Fehlern: ${parts.join(", ")}`
      );
    } catch (err) {
      setError(err.message || "Benachrichtigung fehlgeschlagen");
    } finally {
      setNotifyBusy(false);
    }
  }

  const otherAlternatives = (event.alternatives || []).filter(
    (alt) =>
      alt &&
      (alt.species_en || "").toLowerCase() !== (event.species_en || "").toLowerCase() &&
      (alt.scientific_name || "") !== (event.scientific_name || "")
  );
  const frames = event.frame_urls || [];
  const showVideo = Boolean(event.clip_url) && frameIndex < 0;
  const currentImageUrl =
    frames[frameIndex >= 0 ? frameIndex : 0] || event.snapshot_url || null;

  return (
    <Modal
      title={event.species_de || event.category_label || "Ereignis"}
      subtitle={`${event.camera_name} · ${formatDateTime(event.started_at)}`}
      onClose={onClose}
      wide
    >
      {error ? <div className="banner banner-danger">{error}</div> : null}
      <div className="detail-grid">
        <div className="detail-media">
          {showVideo ? (
            <video
              key={event.clip_url}
              controls
              autoPlay
              muted
              loop
              playsInline
              poster={event.snapshot_url || undefined}
            >
              <source src={event.clip_url} type="video/mp4" />
            </video>
          ) : currentImageUrl ? (
            <div className="detail-image-wrap">
              <img src={currentImageUrl} alt={event.species_de || "Ereignis"} />
              {event.motion_bbox && showBbox ? (
                <div
                  className="motion-bbox"
                  title="Erkannter Bewegungsbereich"
                  style={{
                    left: `${event.motion_bbox.x * 100}%`,
                    top: `${event.motion_bbox.y * 100}%`,
                    width: `${event.motion_bbox.w * 100}%`,
                    height: `${event.motion_bbox.h * 100}%`,
                  }}
                >
                  <span>Bewegung</span>
                </div>
              ) : null}
            </div>
          ) : (
            <div className="thumb-placeholder big">🦌</div>
          )}
          {frames.length > 1 || event.clip_url ? (
            <div className="frame-strip">
              {event.clip_url ? (
                <button
                  type="button"
                  className={`frame-thumb video-thumb ${showVideo ? "active" : ""}`}
                  onClick={() => setFrameIndex(-1)}
                >
                  ▶ Clip
                </button>
              ) : null}
              {frames.map((url, index) => (
                <button
                  type="button"
                  key={url}
                  className={`frame-thumb ${!showVideo && frameIndex === index ? "active" : ""}`}
                  onClick={() => setFrameIndex(index)}
                  aria-label={`Bild ${index + 1}`}
                >
                  <img src={url} alt={`Aufnahme ${index + 1}`} loading="lazy" />
                  <span>{index + 1}</span>
                </button>
              ))}
            </div>
          ) : null}
          <div className="detail-links">
            {currentImageUrl ? (
              <a href={currentImageUrl} target="_blank" rel="noreferrer" className="btn ghost small">
                Snapshot öffnen
              </a>
            ) : null}
            {event.clip_url ? (
              <a href={event.clip_url} target="_blank" rel="noreferrer" className="btn ghost small">
                Clip herunterladen
              </a>
            ) : null}
            {event.motion_bbox && !showVideo ? (
              <label className="bbox-toggle">
                <input
                  type="checkbox"
                  checked={showBbox}
                  onChange={(e) => setShowBbox(e.target.checked)}
                />
                Bewegungsrahmen
              </label>
            ) : null}
          </div>
        </div>

        <div className="detail-info">
          <div className="detail-head">
            <div>
              <h3>{event.species_de || "Unbestimmt"}</h3>
              <div className="muted italic">
                {event.scientific_name || event.species_en || "–"}
              </div>
            </div>
            <div className="badge-row">
              <Badge tone={event.category === "animal" ? "ok" : event.category === "person" ? "warn" : "neutral"}>
                {CATEGORY_LABELS[event.category] || event.category}
              </Badge>
              {event.manual_override ? <Badge tone="neutral">Manuell</Badge> : null}
              {event.false_positive ? <Badge tone="danger">Fehlalarm</Badge> : null}
              {event.reviewed && !event.false_positive ? <Badge tone="ok">Geprüft</Badge> : null}
              {!event.reviewed && !event.false_positive ? <Badge tone="warn">Ungeprüft</Badge> : null}
            </div>
          </div>

          {event.ai_status === "analyzed" ? (
            <ConfidenceBar value={event.confidence} />
          ) : (
            <div className="banner banner-info small-banner">
              {AI_STATUS_LABELS[event.ai_status] || event.ai_status}
              {event.ai_error ? `: ${event.ai_error}` : ""}
            </div>
          )}

          <dl className="detail-kv">
            <dt>Kamera</dt>
            <dd>{event.camera_name}</dd>
            <dt>Zeitpunkt</dt>
            <dd>{formatDateTime(event.started_at)}</dd>
            <dt>Bewegung</dt>
            <dd>{formatPercent(event.motion_score)} der Bildfläche</dd>
            <dt>KI-Status</dt>
            <dd>{AI_STATUS_LABELS[event.ai_status] || event.ai_status}</dd>
            <dt>Aufnahme</dt>
            <dd>{frames.length > 1 ? `${frames.length} Burst-Bilder` : "1 Bild"}</dd>
            <dt>Clip</dt>
            <dd>{event.clip_url ? "vorhanden" : "keiner"}</dd>
            <dt>Benachrichtigung</dt>
            <dd>{notifyStatusText(event)}</dd>
          </dl>

          {notifyMessage ? (
            <div className="banner banner-info small-banner">{notifyMessage}</div>
          ) : null}

          {otherAlternatives.length > 0 ? (
            <div className="alternatives">
              <div className="muted small">Weitere Kandidaten</div>
              {otherAlternatives.slice(0, 3).map((alt, index) => (
                <div className="alternative-row" key={`${alt.species_en}-${index}`}>
                  <span>{alt.species_de || alt.species_en}</span>
                  <span className="muted small">{formatPercent(alt.confidence)}</span>
                </div>
              ))}
            </div>
          ) : null}

          <div className="correction-box">
            <button
              className="btn ghost small"
              onClick={() => setShowCorrect((value) => !value)}
              disabled={busy}
            >
              {showCorrect ? "Korrektur schließen" : "✎ Art manuell korrigieren"}
            </button>
            {showCorrect ? (
              <div className="correction-form">
                {optionsError ? (
                  <div className="banner banner-danger small-banner">{optionsError}</div>
                ) : null}
                <label className="field">
                  <span>Häufige Arten</span>
                  <select defaultValue="" onChange={(e) => applyOption(e.target.value)}>
                    <option value="">– auswählen –</option>
                    {options.map((opt, index) => (
                      <option key={`${opt.species_de}-${opt.category}`} value={index}>
                        {opt.species_de} ({CATEGORY_LABELS[opt.category] || opt.category})
                      </option>
                    ))}
                  </select>
                </label>
                <div className="field-pair">
                  <label className="field">
                    <span>Anzeigename *</span>
                    <input
                      type="text"
                      value={correction.species_de}
                      onChange={(e) =>
                        setCorrection((prev) => ({ ...prev, species_de: e.target.value }))
                      }
                    />
                  </label>
                  <label className="field">
                    <span>Kategorie</span>
                    <select
                      value={correction.category}
                      onChange={(e) =>
                        setCorrection((prev) => ({ ...prev, category: e.target.value }))
                      }
                    >
                      {Object.entries(CATEGORY_LABELS).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <div className="field-pair">
                  <label className="field">
                    <span>Englischer Name</span>
                    <input
                      type="text"
                      value={correction.species_en}
                      onChange={(e) =>
                        setCorrection((prev) => ({ ...prev, species_en: e.target.value }))
                      }
                    />
                  </label>
                  <label className="field">
                    <span>Wissenschaftlicher Name</span>
                    <input
                      type="text"
                      value={correction.scientific_name}
                      onChange={(e) =>
                        setCorrection((prev) => ({
                          ...prev,
                          scientific_name: e.target.value,
                        }))
                      }
                    />
                  </label>
                </div>
                <div className="action-row">
                  <button className="btn primary small" onClick={saveCorrection} disabled={busy}>
                    {busy ? "Speichere …" : "Korrektur übernehmen"}
                  </button>
                  <button
                    className="btn ghost small"
                    onClick={() => setShowCorrect(false)}
                    disabled={busy}
                  >
                    Abbrechen
                  </button>
                </div>
              </div>
            ) : null}
          </div>

          <div className="action-row">
            {event.false_positive ? (
              <button
                className="btn ghost"
                disabled={busy}
                onClick={() => patch({ false_positive: false })}
              >
                Fehlalarm aufheben
              </button>
            ) : (
              <>
                {!event.reviewed ? (
                  <button
                    className="btn primary"
                    disabled={busy}
                    onClick={() => patch({ reviewed: true, false_positive: false })}
                  >
                    ✓ Bestätigen
                  </button>
                ) : null}
                <button
                  className="btn ghost"
                  disabled={busy}
                  onClick={() => patch({ false_positive: true })}
                >
                  ✕ Fehlalarm
                </button>
              </>
            )}
            <button
              className="btn ghost"
              disabled={busy || notifyBusy}
              onClick={resendNotify}
              title="Sendet dieses Ereignis über die aktivierten Kanäle (ignoriert Filter)"
            >
              {notifyBusy ? "Sende …" : "📣 Erneut benachrichtigen"}
            </button>
            <button className="btn danger" disabled={busy} onClick={remove}>
              🗑 Löschen
            </button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

export default function Events({ onNavigate }) {
  const [cameras, setCameras] = useState([]);
  const [species, setSpecies] = useState([]);
  const [filters, setFilters] = useState({
    camera_id: "",
    category: "",
    species: "",
    period: "7",
    unreviewed: false,
    q: "",
  });
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(null);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api("/api/cameras"), api("/api/species")])
      .then(([cameraData, speciesData]) => {
        if (cancelled) return;
        setCameras(cameraData.items || []);
        setSpecies((speciesData.items || []).filter((item) => item.species_de));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(async () => {
      setLoading(true);
      try {
        const data = await api(`/api/events${qs(buildParams(filters, 0, PAGE_SIZE))}`);
        if (cancelled) return;
        setItems(data.items || []);
        setTotal(data.total || 0);
        setError("");
      } catch (err) {
        if (!cancelled) setError(err.message || "Ereignisse konnten nicht geladen werden");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, 180);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [filters, refreshKey]);

  const csvHref = useMemo(() => {
    const params = buildParams(filters, 0, 500);
    delete params.limit;
    delete params.offset;
    return `/api/events/export.csv${qs(params)}`;
  }, [filters]);

  async function loadMore() {
    setLoadingMore(true);
    try {
      const data = await api(`/api/events${qs(buildParams(filters, items.length, PAGE_SIZE))}`);
      setItems((prev) => [...prev, ...(data.items || [])]);
      setTotal(data.total || 0);
    } catch (err) {
      setError(err.message || "Nachladen fehlgeschlagen");
    } finally {
      setLoadingMore(false);
    }
  }

  function updateFilter(key, value) {
    setFilters((prev) => ({ ...prev, [key]: value }));
  }

  function refresh() {
    setRefreshKey((key) => key + 1);
  }

  return (
    <div className="stack">
      <ErrorBox message={error} onRetry={refresh} />

      <div className="panel filters-panel">
        <div className="filters-bar">
          <label className="field compact">
            <span>Kamera</span>
            <select
              value={filters.camera_id}
              onChange={(e) => updateFilter("camera_id", e.target.value)}
            >
              <option value="">Alle Kameras</option>
              {cameras.map((camera) => (
                <option key={camera.id} value={camera.id}>
                  {camera.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field compact">
            <span>Kategorie</span>
            <select
              value={filters.category}
              onChange={(e) => updateFilter("category", e.target.value)}
            >
              <option value="">Alle</option>
              {Object.entries(CATEGORY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="field compact">
            <span>Art</span>
            <select
              value={filters.species}
              onChange={(e) => updateFilter("species", e.target.value)}
            >
              <option value="">Alle Arten</option>
              {species.map((item) => (
                <option key={`${item.species_de}-${item.category}`} value={item.species_de}>
                  {item.species_de} ({item.count})
                </option>
              ))}
            </select>
          </label>
          <label className="field compact">
            <span>Zeitraum</span>
            <select
              value={filters.period}
              onChange={(e) => updateFilter("period", e.target.value)}
            >
              <option value="today">Heute</option>
              <option value="7">7 Tage</option>
              <option value="30">30 Tage</option>
              <option value="all">Alles</option>
            </select>
          </label>
          <label className="field compact grow">
            <span>Suche</span>
            <input
              type="search"
              placeholder="Art, Kamera …"
              value={filters.q}
              onChange={(e) => updateFilter("q", e.target.value)}
            />
          </label>
          <label className="check-line">
            <input
              type="checkbox"
              checked={filters.unreviewed}
              onChange={(e) => updateFilter("unreviewed", e.target.checked)}
            />
            nur ungeprüft
          </label>
        </div>
        <div className="filters-foot">
          <span className="muted small">
            {total} Ereignis{total === 1 ? "" : "se"} gefunden
          </span>
          <div className="button-row">
            <a className="btn ghost small" href={csvHref}>
              ⬇ CSV-Export
            </a>
            <button className="btn ghost small" onClick={refresh}>
              ⟳ Aktualisieren
            </button>
          </div>
        </div>
      </div>

      {loading && items.length === 0 ? (
        <Spinner label="Lade Ereignisse …" />
      ) : items.length === 0 ? (
        <EmptyState
          icon="🔎"
          title="Keine Ereignisse gefunden"
          text={
            cameras.length === 0
              ? "Noch keine Kamera eingerichtet – pflege zuerst einen RTSP-Stream ein."
              : "Für die gewählten Filter gibt es keine Treffer."
          }
          action={
            cameras.length === 0 ? (
              <button className="btn primary" onClick={() => onNavigate("cameras")}>
                Kamera hinzufügen
              </button>
            ) : null
          }
        />
      ) : (
        <>
          <div className="event-grid">
            {items.map((event) => (
              <article
                key={event.id}
                className={`event-card ${event.false_positive ? "is-false" : ""}`}
                onClick={() => setSelected(event)}
              >
                <div className="event-thumb">
                  {event.snapshot ? (
                    <img
                      src={event.snapshot_url}
                      alt={event.species_de || "Ereignis"}
                      loading="lazy"
                      onError={(e) => {
                        e.currentTarget.style.display = "none";
                      }}
                    />
                  ) : (
                    <span className="thumb-placeholder">🦌</span>
                  )}
                  <div className="event-badges">
                    {event.false_positive ? <Badge tone="danger">Fehlalarm</Badge> : null}
                    {event.manual_override ? <Badge tone="neutral">Manuell</Badge> : null}
                    {!event.reviewed && !event.false_positive ? <Badge tone="warn">Neu</Badge> : null}
                  </div>
                  {event.clip_url ? <span className="clip-chip">▶ Clip</span> : null}
                  {(event.frame_urls || []).length > 1 ? (
                    <span className="frame-chip">{event.frame_urls.length} Bilder</span>
                  ) : null}
                </div>
                <div className="event-body">
                  <div className="event-title-row">
                    <div>
                      <div className="event-species">
                        {event.species_de ||
                          (event.ai_status === "pending" ? "Wird bestimmt …" : "Unbestimmt")}
                      </div>
                      <div className="muted small italic">
                        {event.scientific_name || event.species_en || ""}
                      </div>
                    </div>
                    <span
                      className={`cat-dot cat-${event.category}`}
                      title={event.category_label}
                    />
                  </div>
                  <div className="muted small">
                    {event.camera_name} · {formatDateTime(event.started_at)}
                  </div>
                  {event.ai_status === "analyzed" ? (
                    <ConfidenceBar value={event.confidence} />
                  ) : (
                    <div className="muted small">
                      {AI_STATUS_LABELS[event.ai_status] || event.ai_status}
                      {event.ai_error ? `: ${event.ai_error}` : ""}
                    </div>
                  )}
                </div>
              </article>
            ))}
          </div>
          {items.length < total ? (
            <div className="center-row">
              <button className="btn ghost" onClick={loadMore} disabled={loadingMore}>
                {loadingMore ? "Lade …" : `Mehr laden (${items.length} von ${total})`}
              </button>
            </div>
          ) : null}
        </>
      )}

      {selected ? (
        <EventDetail
          event={selected}
          onClose={() => setSelected(null)}
          onChanged={(updated) => {
            setSelected(updated);
            setItems((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
            refresh();
          }}
          onDeleted={(id) => {
            setSelected(null);
            setItems((prev) => prev.filter((item) => item.id !== id));
            refresh();
          }}
        />
      ) : null}
    </div>
  );
}
