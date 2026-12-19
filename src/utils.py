"""Utilitários compartilhados do lyric-video-maker.

Tudo aqui é portável (Linux / Termux / Windows): nada de caminhos
absolutos fixos, nada de comando exclusivo de um SO.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

# Raiz do projeto: src/.. (um nível acima de src/). No executável
# (PyInstaller) os dados embutidos ficam em sys._MEIPASS; no Android
# (Chaquopy) o prepare copia a árvore p/ dentro do APK. Nos dois
# casos BASE_DIR aponta p/ onde estão static/, presets/ e assets/.
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
ASSETS_DIR = BASE_DIR / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
PRESETS_DIR = BASE_DIR / "presets"


def _data_dir() -> Path:
    """Onde ficam output/temp/cache (precisa ser gravável).

    Rodando do código-fonte: a própria pasta do projeto, como sempre.
    Executável/Android: pasta de dados do usuário — BEBEZAO_DATA_DIR
    manda (o Android passa o filesDir do app); senão, LOCALAPPDATA no
    Windows e ~/.local/share no Linux.
    """
    env = os.environ.get("BEBEZAO_DATA_DIR")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        if sys.platform.startswith("win"):
            base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        else:
            base = Path(os.environ.get("XDG_DATA_HOME",
                                       Path.home() / ".local" / "share"))
        return base / "BebezaoCuts"
    return BASE_DIR


DATA_DIR = _data_dir()
OUTPUT_DIR = DATA_DIR / "output"
TEMP_DIR = DATA_DIR / "temp"
CACHE_DIR = DATA_DIR / "cache"
# Fontes enviadas pelo usuário: no executável a pasta embutida é só
# leitura, então upload vai p/ a pasta de dados (e list_fonts lê as
# duas). Do código-fonte, DATA_DIR == BASE_DIR e nada muda.
USER_FONTS_DIR = DATA_DIR / "assets" / "fonts"

for _d in (OUTPUT_DIR, TEMP_DIR, CACHE_DIR, USER_FONTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def find_tool(name: str) -> str | None:
    """Localiza ffmpeg/ffprobe: env > embutido no executável > PATH.

    O executável (Linux/Windows) e o APK levam ffmpeg+ffprobe dentro
    (pasta bin/ ao lado dos dados, ou FFMPEG_BIN apontando p/ o
    binário nativo no Android) — o usuário não instala nada. Do
    código-fonte, vale o PATH de sempre (Termux: `pkg install ffmpeg`).
    """
    env_var = {"ffmpeg": "FFMPEG_BIN", "ffprobe": "FFPROBE_BIN"}.get(name)
    if env_var and os.environ.get(env_var):
        candidate = os.environ[env_var]
        if Path(candidate).exists():
            return candidate
    exe = name + (".exe" if sys.platform.startswith("win") else "")
    for base in (BASE_DIR / "bin", Path(sys.executable).resolve().parent / "bin"):
        candidate = base / exe
        if candidate.exists():
            return str(candidate)
    return shutil.which(name)


def ffmpeg_available() -> bool:
    return find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None


def tools_status() -> dict:
    """Status das ferramentas externas, para a GUI mostrar o erro certo."""
    ffmpeg = find_tool("ffmpeg")
    ffprobe = find_tool("ffprobe")
    try:
        import faster_whisper  # noqa: F401
        whisper = "faster-whisper"
    except Exception:
        try:
            import whisper  # noqa: F401
            whisper = "openai-whisper"
        except Exception:
            whisper = None
    try:
        import librosa  # noqa: F401
        beat_engine = "librosa"
    except Exception:
        beat_engine = "numpy-fallback"
    try:
        import onnxruntime  # noqa: F401
        yolo = "onnxruntime"
    except Exception:
        yolo = None
    import importlib.util
    youtube = importlib.util.find_spec("yt_dlp") is not None
    return {
        "ffmpeg": ffmpeg,
        "ffprobe": ffprobe,
        "ffmpeg_ok": bool(ffmpeg and ffprobe),
        "whisper": whisper,
        "beat_engine": beat_engine,
        "yolo": yolo,
        "youtube": youtube,
    }


def safe_filename(name: str) -> str:
    """Remove caracteres perigosos de um nome de arquivo enviado pelo usuário."""
    name = Path(name).name
    name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", name).strip()
    return name or f"arquivo-{uuid.uuid4().hex[:8]}"


def new_job_id() -> str:
    return uuid.uuid4().hex[:12]


def probe_duration(path: str | Path) -> float | None:
    """Duração em segundos via ffprobe (None se falhar / sem ffprobe)."""
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "quiet", "-show_entries", "format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        return None


def probe_size(path: str | Path) -> tuple[int, int] | None:
    """(largura, altura) do primeiro stream de vídeo, ou None."""
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "quiet", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        s = json.loads(out.stdout)["streams"][0]
        return int(s["width"]), int(s["height"])
    except Exception:
        return None
