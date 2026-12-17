import { useEffect } from "react";

export function Badge({ tone = "neutral", children }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function Spinner({ label }) {
  return (
    <div className="spinner-row">
      <span className="spinner" />
      {label ? <span className="muted">{label}</span> : null}
    </div>
  );
}

export function ErrorBox({ message, onRetry }) {
  if (!message) return null;
  return (
    <div className="banner banner-danger">
      <span>⚠ {message}</span>
      {onRetry ? (
        <button className="btn ghost small" onClick={onRetry}>
          Erneut versuchen
        </button>
      ) : null}
    </div>
  );
}

export function EmptyState({ icon = "🦌", title, text, action }) {
  return (
    <div className="empty-state">
      <div className="empty-icon">{icon}</div>
      <h3>{title}</h3>
      {text ? <p className="muted">{text}</p> : null}
      {action || null}
    </div>
  );
}

export function Modal({ title, subtitle, onClose, children, wide = false }) {
  useEffect(() => {
    const handler = (event) => {
      if (event.key === "Escape") onClose?.();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose?.()}>
      <div className={`modal ${wide ? "modal-wide" : ""}`} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div>
            <h2>{title}</h2>
            {subtitle ? <p className="muted small">{subtitle}</p> : null}
          </div>
          <button className="modal-close" onClick={onClose} aria-label="Schließen">
            ✕
          </button>
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}

export function StatusPill({ state, labels, toneMap }) {
  const label = labels?.[state] || state || "unbekannt";
  const tone = toneMap?.[state] || (state === "online" || state === "ready" || state === "analyzed" ? "ok" : state === "error" || state === "offline" ? "danger" : "neutral");
  return (
    <span className={`status-pill status-${tone}`}>
      <span className="status-dot" />
      {label}
    </span>
  );
}

export function ConfidenceBar({ value }) {
  const pct = Math.max(0, Math.min(100, Math.round(Number(value || 0) * 100)));
  const tone = pct >= 80 ? "ok" : pct >= 50 ? "warn" : "low";
  return (
    <div className="confidence" title={`Konfidenz ${pct} %`}>
      <div className="confidence-track">
        <div className={`confidence-fill confidence-${tone}`} style={{ width: `${pct}%` }} />
      </div>
      <span className="confidence-value">{pct} %</span>
    </div>
  );
}
