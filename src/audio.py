"""Entrada de áudio: mixagem final + vocal isolado (opcional).

Regra central do projeto: o Whisper transcreve SEMPRE a faixa vocal
isolada quando ela for enviada. Só se não houver vocal é que o Whisper
roda no mix (e a GUI avisa que o instrumental pode atrapalhar).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .utils import find_tool


def to_wav_16k_mono(src: str | Path, dst: str | Path) -> Path:
    """Converte qualquer áudio para WAV 16 kHz mono — formato ideal p/ Whisper.

    Processa em stream pelo ffmpeg, sem carregar o arquivo todo na RAM,
    o que importa no Termux / máquinas com pouca memória.
    """
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg não encontrado. Instale o ffmpeg e tente de novo.")
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src),
           "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not dst.exists():
        raise RuntimeError(f"Falha ao converter áudio para WAV: {r.stderr.strip()[:500]}")
    return dst


def pick_transcription_source(mix_path: str | Path | None,
                              vocal_path: str | Path | None) -> tuple[Path, str]:
    """Escolhe a fonte da transcrição. Retorna (caminho, origem).

    origem é "vocal" (preferido) ou "mix" (fallback, com aviso na GUI).
    """
    if vocal_path and Path(vocal_path).exists():
        return Path(vocal_path), "vocal"
    if mix_path and Path(mix_path).exists():
        return Path(mix_path), "mix"
    raise ValueError("Envie ao menos o áudio da mixagem final.")
