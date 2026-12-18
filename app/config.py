"""Konfiguration und Laufzeit-Einstellungen für WildWacht."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "WildWacht"
APP_VERSION = "1.1.0"
ONE_LINER_RAW = (
    "https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh"
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "ja"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


@dataclass
class Settings:
    """Laufzeitkonfiguration (per Umgebungsvariablen überschreibbar)."""

    data_dir: Path
    db_path: Path
    media_dir: Path
    static_dir: Path
    port: int = 8786
    host: str = "0.0.0.0"
    workers: bool = True
    ai_enabled: bool = True
    ai_backend: str = "onnx"  # onnx (schnell) | speciesnet (PyTorch) | mock | none
    ai_model: str = ""  # optional: lokaler ONNX-Pfad/URL bzw. SpeciesNet-Modellname
    auth_user: str = ""  # optionaler HTTP-Basic-Schutz (nur wenn beide gesetzt)
    auth_password: str = ""
    country: str = "DEU"
    mock_species: str = "Red fox"
    mock_confidence: float = 0.92
    clip_enabled_default: bool = True
    clip_seconds_default: int = 8
    clip_fps: int = 5
    preview_max_width: int = 1280
    motion_check_interval: int = 5
    rtsp_timeout_seconds: int = 10
    retention_check_interval: int = 3600
    clean_on_start: bool = True

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        (self.media_dir / "events").mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    """Liest die Settings aus Umgebungsvariablen (Defaults für den LXC)."""
    data_dir = Path(
        os.environ.get("WILDWACHT_DATA_DIR", "/var/lib/wildwacht")
    ).expanduser()
    db_path = Path(
        os.environ.get("WILDWACHT_DB_PATH", str(data_dir / "wildwacht.sqlite3"))
    ).expanduser()
    media_dir = Path(
        os.environ.get("WILDWACHT_MEDIA_DIR", str(data_dir / "media"))
    ).expanduser()
    static_dir = Path(
        os.environ.get(
            "WILDWACHT_STATIC_DIR",
            str(Path(__file__).resolve().parent / "static"),
        )
    ).expanduser()
    backend = os.environ.get("WILDWACHT_AI_BACKEND", "onnx").strip().lower()
    ai_enabled = _env_bool("WILDWACHT_AI_ENABLED", True)
    if backend in {"none", "off", "disabled", "0", "false"}:
        ai_enabled = False
        backend = "none"
    elif backend in {"onnx", "speciesnet-onnx", "onnxruntime"}:
        backend = "onnx"
    elif backend in {"speciesnet", "torch"}:
        backend = "speciesnet"
    elif backend != "mock":
        backend = "onnx"

    return Settings(
        data_dir=data_dir,
        db_path=db_path,
        media_dir=media_dir,
        static_dir=static_dir,
        port=_env_int("WILDWACHT_PORT", 8786),
        workers=_env_bool("WILDWACHT_WORKERS", True),
        ai_enabled=ai_enabled,
        ai_backend=backend,
        ai_model=os.environ.get("WILDWACHT_AI_MODEL", "").strip(),
        auth_user=os.environ.get("WILDWACHT_AUTH_USER", "").strip(),
        auth_password=os.environ.get("WILDWACHT_AUTH_PASSWORD", ""),
        country=os.environ.get("WILDWACHT_COUNTRY", "DEU").strip().upper() or "DEU",
        mock_species=os.environ.get("WILDWACHT_MOCK_SPECIES", "Red fox").strip()
        or "Red fox",
        mock_confidence=_env_float("WILDWACHT_MOCK_CONFIDENCE", 0.92),
        clip_enabled_default=_env_bool("WILDWACHT_CLIP_ENABLED", True),
        clip_seconds_default=max(1, _env_int("WILDWACHT_CLIP_SECONDS", 8)),
        clip_fps=max(1, _env_int("WILDWACHT_CLIP_FPS", 5)),
        preview_max_width=max(320, _env_int("WILDWACHT_PREVIEW_MAX_WIDTH", 1280)),
        motion_check_interval=max(1, _env_int("WILDWACHT_MOTION_CHECK_INTERVAL", 5)),
        rtsp_timeout_seconds=max(3, _env_int("WILDWACHT_RTSP_TIMEOUT", 10)),
        retention_check_interval=max(
            60, _env_int("WILDWACHT_RETENTION_INTERVAL", 3600)
        ),
    )
