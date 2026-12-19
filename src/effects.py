"""Efeitos visuais: squash & stretch, zoom, pan, shake, fades.

Tudo é traduzido para filtros ffmpeg (filter_complex) em render.py.
Aqui ficam as decisões de *parâmetro* — quanto comprimir, quando
pulsar — para a GUI poder mostrar e o renderizador só executar.
"""
from __future__ import annotations

import math


def squash_stretch_params(mode: str, intensity: float = 0.25) -> tuple[float, float]:
    """(scale_x, scale_y) do squash & stretch.

    mode: "none" | "compress_h" (comprime horizontal, estica vertical)
          | "stretch_h" (o inverso) | "pulse" (animado na batida, ver render.py)
    intensity 0..0.5: quanto comprimir/esticar.
    """
    i = max(0.0, min(0.5, intensity))
    if mode == "compress_h":
        return (1.0 - i, 1.0 + i)
    if mode == "stretch_h":
        return (1.0 + i, 1.0 - i)
    return (1.0, 1.0)


def zoom_factor_at(t: float, duration: float, start: float = 1.0,
                   end: float = 1.15) -> float:
    """Zoom progressivo linear ao longo do vídeo (1.0 -> 1.15 por padrão)."""
    if duration <= 0:
        return start
    return start + (end - start) * (t / duration)


def pulse_on_beat(t: float, beats: list[float], window: float = 0.12) -> float:
    """1.0 no instante da batida, decaindo para 0 — usado p/ zoom/shake.

    Retorna 0..1: 1 = exatamente na batida.
    """
    if not beats:
        return 0.0
    nearest = min(beats, key=lambda b: abs(b - t))
    d = abs(t - nearest)
    return max(0.0, 1.0 - d / window) if d < window else 0.0


def shake_offset(t: float, beats: list[float], amplitude: int = 6) -> tuple[int, int]:
    """Deslocamento (x, y) de tremor leve, só perto da batida."""
    p = pulse_on_beat(t, beats)
    if p <= 0:
        return (0, 0)
    # Onda pseudo-aleatória determinística (sem random — render reproduzível).
    x = int(amplitude * p * math.sin(t * 47.0))
    y = int(amplitude * p * math.cos(t * 39.0))
    return (x, y)
