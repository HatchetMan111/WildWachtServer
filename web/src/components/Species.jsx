import { useEffect, useMemo, useState } from "react";
import { api, qs } from "../api.js";
import {
  CATEGORY_LABELS,
  formatDateTime,
  formatPercent,
  formatRelative,
} from "../format.js";
import { Badge, EmptyState, ErrorBox, Modal, Spinner } from "./ui.jsx";

const CATEGORY_FILTERS = [
  { id: "all", label: "Alle" },
  { id: "animal", label: "Tiere" },
  { id: "person", label: "Menschen" },
  { id: "vehicle", label: "Fahrzeuge" },
];

function SpeciesDetail({ item, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError("");
    api(`/api/species/detail${qs({ name: item.species_de, category: item.category })}`)
      .then((result) => {
        if (!cancelled) setData(result);
      })
      .catch((err) => {
        if (!cancelled) setError(err.message || "Art konnte nicht geladen werden");
      });
    return () => {
      cancelled = true;
    };
  }, [item.species_de, item.category]);

  const best = data?.best_event;
  const events = data?.events || [];

  return (
    <Modal
      title={item.species_de}
      subtitle={`${CATEGORY_LABELS[item.category] || item.category} · Steckbrief und Beobachtungen`}
      onClose={onClose}
      wide
    >
      {error ? <div className="banner banner-danger">{error}</div> : null}
      {!data && !error ? <Spinner label="Lade Steckbrief …" /> : null}
      {data ? (
        <div className="stack">
          <div className="species-detail-grid">
            <div className="species-detail-media">
              {best?.snapshot_url ? (
                <img src={best.snapshot_url} alt={item.species_de} />
              ) : (
                <div className="thumb-placeholder big">🦌</div>
              )}
              {best?.started_at ? (
                <div className="muted small">
                  Bestes Bild · {formatDateTime(best.started_at)}
                  {best.confidence ? ` · ${formatPercent(best.confidence)}` : ""}
                </div>
              ) : null}
            </div>
            <div className="species-detail-info">
              <div className="italic muted">
                {data.scientific_name || data.species_en || "–"}
              </div>
              <div className="badge-row">
                <Badge tone={data.category === "animal" ? "ok" : "neutral"}>
                  {CATEGORY_LABELS[data.category] || data.category}
                </Badge>
              </div>
              <div className="species-detail-stats">
                <div>
                  <div className="stat-value">{data.count}</div>
                  <div className="stat-label">Beobachtungen</div>
                </div>
                <div>
                  <div className="stat-value">{formatPercent(data.avg_confidence || 0)}</div>
                  <div className="stat-label">Ø Konfidenz</div>
                </div>
                <div>
                  <div className="stat-value small-value">{formatDateTime(data.first_seen)}</div>
                  <div className="stat-label">Erster Besuch</div>
                </div>
                <div>
                  <div className="stat-value small-value">{formatDateTime(data.last_seen)}</div>
                  <div className="stat-label">Letzter Besuch</div>
                </div>
              </div>
              <p className="muted small">
                {data.species_en ? `Englisch: ${data.species_en}. ` : ""}
                {data.scientific_name ? `Wissenschaftlich: ${data.scientific_name}. ` : ""}
                Manuelle Korrekturen im Ereignis-Detail werden hier automatisch mitgezählt.
              </p>
            </div>
          </div>

          {events.length > 0 ? (
            <>
              <h3 className="species-gallery-title">
                Letzte Beobachtungen ({events.length})
              </h3>
              <div className="species-gallery">
                {events.map((event) => (
                  <a
                    key={event.id}
                    className="species-gallery-item"
                    href={event.snapshot_url || event.frame_urls?.[0] || "#"}
                    target="_blank"
                    rel="noreferrer"
                    title={`${formatDateTime(event.started_at)} · ${formatPercent(event.confidence)}`}
                  >
                    {event.snapshot_url || event.frame_urls?.[0] ? (
                      <img
                        src={event.snapshot_url || event.frame_urls[0]}
                        alt={event.species_de || item.species_de}
                        loading="lazy"
                        onError={(e) => {
                          e.currentTarget.style.visibility = "hidden";
                        }}
                      />
                    ) : (
                      <span className="thumb-placeholder">🦌</span>
                    )}
                    <span className="gallery-meta">
                      {formatRelative(event.started_at)}
                      {event.confidence ? ` · ${formatPercent(event.confidence)}` : ""}
                    </span>
                  </a>
                ))}
              </div>
            </>
          ) : null}
        </div>
      ) : null}
    </Modal>
  );
}

export default function Species({ onNavigate }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [category, setCategory] = useState("all");
  const [selected, setSelected] = useState(null);

  useEffect(() => {
    let cancelled = false;
    api("/api/species")
      .then((result) => {
        if (!cancelled) {
          setData(result);
          setError("");
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err.message || "Arten konnten nicht geladen werden");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const items = useMemo(() => {
    const list = data?.items || [];
    return category === "all" ? list : list.filter((item) => item.category === category);
  }, [data, category]);

  const maxCount = Math.max(1, ...items.map((item) => item.count));
  const animalSpecies = (data?.items || []).filter(
    (item) => item.category === "animal" && item.species_de
  );

  if (!data && !error) return <Spinner label="Lade Artenliste …" />;

  return (
    <div className="stack">
      <ErrorBox message={error} />

      <div className="stat-grid stat-grid-3">
        <div className="stat-card static">
          <div className="stat-icon">◈</div>
          <div>
            <div className="stat-value">{animalSpecies.length}</div>
            <div className="stat-label">bestimmte Tierarten</div>
          </div>
        </div>
        <div className="stat-card static">
          <div className="stat-icon">≣</div>
          <div>
            <div className="stat-value">{data?.events_total ?? 0}</div>
            <div className="stat-label">Beobachtungen gesamt</div>
          </div>
        </div>
        <div className="stat-card static">
          <div className="stat-icon">🏅</div>
          <div>
            <div className="stat-value">{animalSpecies[0]?.species_de || "–"}</div>
            <div className="stat-label">häufigste Art{animalSpecies[0] ? ` (${animalSpecies[0].count}×)` : ""}</div>
          </div>
        </div>
      </div>

      <div className="filter-chips">
        {CATEGORY_FILTERS.map((item) => (
          <button
            key={item.id}
            className={`chip ${category === item.id ? "active" : ""}`}
            onClick={() => setCategory(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>

      {items.length === 0 ? (
        <EmptyState
          icon="🦌"
          title="Noch keine Arten erkannt"
          text="Sobald die KI Tiere in den Ereignissen bestimmt, erscheinen sie hier mit Häufigkeit und letztem Besuch."
          action={
            <button className="btn primary" onClick={() => onNavigate("cameras")}>
              Kameras verwalten
            </button>
          }
        />
      ) : (
        <div className="panel species-panel">
          <div className="species-head-row">
            <span>#</span>
            <span>Art</span>
            <span>Kategorie</span>
            <span>Häufigkeit</span>
            <span>Letzter Besuch</span>
          </div>
          {items.map((item, index) => (
            <button
              type="button"
              className="species-row clickable"
              key={`${item.species_de}-${item.species_en}-${item.category}`}
              onClick={() => setSelected(item)}
              title="Steckbrief und Beobachtungen öffnen"
            >
              <span className="species-rank">{index + 1}</span>
              <div className="species-name-cell">
                <div className="species-name-main">{item.species_de}</div>
                <div className="muted small italic">
                  {item.scientific_name || item.species_en || "–"}
                </div>
              </div>
              <div>
                <Badge tone={item.category === "animal" ? "ok" : "neutral"}>
                  {CATEGORY_LABELS[item.category] || item.category}
                </Badge>
              </div>
              <div className="species-count-cell">
                <div className="species-bar-track">
                  <div
                    className="species-bar-fill"
                    style={{ width: `${(item.count / maxCount) * 100}%` }}
                  />
                </div>
                <span className="species-count">{item.count}×</span>
              </div>
              <div className="muted small" title={formatDateTime(item.last_seen)}>
                {formatRelative(item.last_seen)}
                <div className="species-first">seit {formatDateTime(item.first_seen)}</div>
              </div>
            </button>
          ))}
        </div>
      )}

      {selected ? (
        <SpeciesDetail item={selected} onClose={() => setSelected(null)} />
      ) : null}
    </div>
  );
}
