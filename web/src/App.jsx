import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import { AI_STATE_LABELS } from "./format.js";
import Cameras from "./components/Cameras.jsx";
import Events from "./components/Events.jsx";
import Live from "./components/Live.jsx";
import Overview from "./components/Overview.jsx";
import Settings from "./components/Settings.jsx";
import Species from "./components/Species.jsx";

const TABS = [
  {
    id: "overview",
    label: "Übersicht",
    icon: "◎",
    hint: "Aktivität, Kameras und aktuelle Beobachtungen auf einen Blick",
  },
  {
    id: "live",
    label: "Live",
    icon: "▣",
    hint: "Alle RTSP-Kameras in Echtzeit",
  },
  {
    id: "events",
    label: "Ereignisse",
    icon: "≣",
    hint: "Bewegungsereignisse, Burst-Bilder, Clips, Artbestimmung und Korrekturen",
  },
  {
    id: "species",
    label: "Arten",
    icon: "◈",
    hint: "Erkannte Tierarten mit Steckbrief, Galerie und letztem Besuch",
  },
  {
    id: "cameras",
    label: "Kameras",
    icon: "▤",
    hint: "RTSP-Streams, Bewegungszonen und Tag/Nacht-Profile verwalten",
  },
  {
    id: "settings",
    label: "Einstellungen",
    icon: "⚙",
    hint: "Aufbewahrung, Aufnahme, Benachrichtigungen, KI und System",
  },
];

function tabFromHash() {
  const id = (window.location.hash || "").replace(/^#\/?/, "");
  return TABS.some((tab) => tab.id === id) ? id : "overview";
}

export default function App() {
  const [tab, setTab] = useState(tabFromHash);
  const [overview, setOverview] = useState(null);
  const [overviewError, setOverviewError] = useState("");

  const loadOverview = useCallback(async () => {
    try {
      const data = await api("/api/overview");
      setOverview(data);
      setOverviewError("");
    } catch (err) {
      setOverviewError(err.message || "Backend nicht erreichbar");
    }
  }, []);

  useEffect(() => {
    loadOverview();
    const timer = setInterval(loadOverview, 8000);
    return () => clearInterval(timer);
  }, [loadOverview]);

  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  function navigate(next) {
    setTab(next);
    if (window.location.hash !== `#${next}`) {
      window.history.replaceState(null, "", `#${next}`);
    }
    loadOverview();
  }

  const active = TABS.find((item) => item.id === tab) || TABS[0];
  const ai = overview?.ai;
  const aiState = ai?.state || "idle";
  const camerasTotal = overview?.cameras_total ?? 0;
  const camerasOnline = overview?.cameras_online ?? 0;
  const authEnabled = Boolean(overview?.auth_enabled);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">🦌</div>
          <div>
            <div className="brand-name">WildWacht</div>
            <div className="brand-sub">RTSP-Wildkamera</div>
          </div>
        </div>
        <nav className="nav">
          {TABS.map((item) => (
            <button
              key={item.id}
              className={`nav-btn ${tab === item.id ? "active" : ""}`}
              onClick={() => navigate(item.id)}
            >
              <span className="nav-icon">{item.icon}</span>
              {item.label}
              {item.id === "events" && overview?.unreviewed > 0 ? (
                <span className="nav-count">{overview.unreviewed}</span>
              ) : null}
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className={`sensor-line ${aiState === "error" ? "danger" : ""}`}>
            <span className={`dot ${aiState === "ready" ? "ok" : aiState === "error" ? "danger" : "warn"}`} />
            KI: {AI_STATE_LABELS[aiState] || aiState}
          </div>
          <div className="sensor-line">
            <span className={`dot ${camerasOnline > 0 ? "ok" : camerasTotal ? "warn" : ""}`} />
            Kameras: {camerasOnline} / {camerasTotal} online
          </div>
          <div className="sidebar-note">
            {authEnabled ? "Passwortschutz aktiv (HTTP Basic)" : "Nur LAN/VPN · kein Login"}
          </div>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div className="topbar-title">
            <h1>{active.label}</h1>
            <p className="muted small">{active.hint}</p>
          </div>
          <div className="topbar-status">
            {overviewError ? (
              <span className="badge badge-danger">Backend nicht erreichbar</span>
            ) : (
              <>
                <span className={`badge ${aiState === "ready" ? "badge-ok" : aiState === "error" ? "badge-danger" : "badge-warn"}`}>
                  KI {AI_STATE_LABELS[aiState] || aiState}
                </span>
                <span className={`badge ${camerasOnline > 0 ? "badge-ok" : "badge-neutral"}`}>
                  {camerasOnline}/{camerasTotal} Kameras
                </span>
              </>
            )}
          </div>
        </header>
        <div className="content">
          {tab === "overview" && (
            <Overview
              overview={overview}
              error={overviewError}
              onReload={loadOverview}
              onNavigate={navigate}
            />
          )}
          {tab === "live" && <Live onNavigate={navigate} overview={overview} />}
          {tab === "events" && <Events onNavigate={navigate} />}
          {tab === "species" && <Species onNavigate={navigate} />}
          {tab === "cameras" && <Cameras onNavigate={navigate} onChanged={loadOverview} />}
          {tab === "settings" && <Settings onChanged={loadOverview} />}
        </div>
      </main>
    </div>
  );
}
