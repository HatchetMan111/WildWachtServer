export function formatDateTime(value) {
  if (!value) return "–";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("de-DE", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatTime(value) {
  if (!value) return "–";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
}

export function formatRelative(value) {
  if (!value) return "noch nie";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const diff = Math.round((Date.now() - date.getTime()) / 1000);
  if (diff < 10) return "gerade eben";
  if (diff < 60) return `vor ${diff} s`;
  if (diff < 3600) return `vor ${Math.round(diff / 60)} min`;
  if (diff < 86400) return `vor ${Math.round(diff / 3600)} h`;
  return `vor ${Math.round(diff / 86400)} Tagen`;
}

export function formatPercent(value) {
  const number = Number(value || 0);
  return `${Math.round(number * 100)} %`;
}

export function maskRtspUrl(url) {
  if (!url) return "";
  return url.replace(/\/\/([^:@/]+):([^@/]+)@/, (_, user) => `//${user}:••••@`);
}

export function dayLabel(isoDate) {
  if (!isoDate) return "";
  const date = new Date(`${isoDate}T12:00:00`);
  return date.toLocaleDateString("de-DE", { weekday: "short" });
}

export function dayShort(isoDate) {
  if (!isoDate) return "";
  const date = new Date(`${isoDate}T12:00:00`);
  return date.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
}

export const CATEGORY_LABELS = {
  animal: "Tier",
  person: "Mensch",
  vehicle: "Fahrzeug",
  blank: "Leer",
  unknown: "Unbekannt",
};

export const CAMERA_STATE_LABELS = {
  online: "Online",
  connecting: "Verbinde …",
  offline: "Offline",
  error: "Fehler",
  disabled: "Deaktiviert",
  inactive: "Inaktiv",
};

export const AI_STATE_LABELS = {
  ready: "bereit",
  loading: "lädt Modell",
  idle: "nicht geladen",
  error: "Fehler",
  disabled: "deaktiviert",
};

export const AI_STATUS_LABELS = {
  capturing: "Aufnahme läuft …",
  pending: "KI läuft …",
  analyzed: "Analysiert",
  error: "KI-Fehler",
  disabled: "KI aus",
};

export const AI_BACKEND_LABELS = {
  "speciesnet-onnx": "SpeciesNet (ONNX, schnell)",
  speciesnet: "SpeciesNet (PyTorch)",
  mock: "Test-Mock",
  none: "Deaktiviert",
};

export function aiBackendLabel(backend) {
  return AI_BACKEND_LABELS[backend] || backend || "–";
}
