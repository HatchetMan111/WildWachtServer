import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { CATEGORY_LABELS, formatDateTime, formatRelative } from "../format.js";
import { Badge, EmptyState, ErrorBox, Spinner } from "./ui.jsx";

const CATEGORY_FILTERS = [
  { id: "all", label: "Alle" },
  { id: "animal", label: "Tiere" },
  { id: "person", label: "Menschen" },
  { id: "vehicle", label: "Fahrzeuge" },
];

export default function Species({ onNavigate }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [category, setCategory] = useState("all");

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
            <div className="species-row" key={`${item.species_de}-${item.species_en}-${item.category}`}>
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
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
