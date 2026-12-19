"""Análise de batida / ritmo (BPM, beats, picos de energia).

Dois motores, em ordem de preferência:
1. librosa (se instalada) — beat_track + onset, o mais preciso.
2. Fallback numpy/scipy — energia RMS por janela + detecção de
   transientes (onset por aumento súbito de energia) + BPM pela
   autocorrelação dos intervalos entre onsets. NÃO quebra sem librosa;
   a GUI informa qual motor foi usado.

Tudo roda localmente, sem GPU, em chunks (o áudio é lido em WAV 16 kHz).
"""
from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path

from .utils import find_tool


def _decode_to_mono_wav(src: str | Path, dst: str | Path) -> Path:
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg não encontrado — necessário para analisar a batida.")
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(src),
                    "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", str(dst)],
                   check=True, capture_output=True, text=True, timeout=600)
    return Path(dst)


def _read_wav_samples(path: str | Path) -> tuple[list[float], int]:
    """Lê um WAV mono 16-bit e devolve (amostras normalizadas, sample_rate)."""
    with wave.open(str(path), "rb") as w:
        sr, n = w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    import array
    a = array.array("h")
    a.frombytes(raw)
    return [x / 32768.0 for x in a], sr


def _fallback_beats(samples: list[float], sr: int,
                    sensitivity: float = 0.5) -> dict:
    """Motor numpy/scipy: energia RMS + onsets + BPM por intervalo mediano."""
    import numpy as np

    y = np.asarray(samples, dtype=np.float64)
    hop = 512                      # ~23 ms a 22050 Hz
    frame = 1024
    n_frames = max(1, (len(y) - frame) // hop)
    rms = np.array([math.sqrt(float(np.mean(y[i * hop:i * hop + frame] ** 2)) + 1e-12)
                    for i in range(n_frames)])
    # Onset: energia sobe rápido em relação à média recente.
    thresh = np.median(rms) + sensitivity * (np.percentile(rms, 90) - np.median(rms))
    onsets: list[float] = []
    for i in range(1, n_frames):
        if rms[i] > thresh and rms[i] > rms[i - 1] * (1.0 + 0.3 * sensitivity):
            t = i * hop / sr
            if not onsets or t - onsets[-1] > 0.15:
                onsets.append(round(t, 3))
    # BPM: intervalo mediano entre onsets (em torno de 60–180 BPM).
    bpm = 0.0
    if len(onsets) >= 4:
        import statistics
        diffs = [b - a for a, b in zip(onsets, onsets[1:]) if 0.25 < b - a < 1.2]
        if diffs:
            bpm = round(60.0 / statistics.median(diffs), 1)
    # Picos de energia: os 20 maiores RMS, com tempo.
    peaks = sorted(
        ((float(rms[i]), round(i * hop / sr, 3)) for i in range(n_frames)),
        reverse=True)[:20]
    peaks = sorted([(t, round(float(e), 4)) for e, t in peaks])
    return {
        "bpm": bpm, "beats": onsets, "onsets": onsets,
        "energy_peaks": [{"time": t, "energy": e} for t, e in peaks],
        "engine": "numpy-fallback",
    }


def analyze_beats(audio_path: str | Path, sensitivity: float = 0.5,
                  tmp_dir: str | Path | None = None) -> dict:
    """Analisa o áudio e devolve BPM, beats, onsets e picos de energia."""
    tmp_dir = Path(tmp_dir) if tmp_dir else Path("temp")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    wav = tmp_dir / "beat-analysis.wav"
    _decode_to_mono_wav(audio_path, wav)

    # Motor 1: librosa, se disponível.
    try:
        import librosa
        y, sr = librosa.load(str(wav), sr=22050, mono=True)
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr, units="time")
        # librosa >= 1.0 devolve tempo como array; versões antigas, escalar.
        try:
            import numpy as _np
            tempo_f = float(_np.asarray(tempo).reshape(-1)[0])
        except Exception:
            tempo_f = float(tempo)
        onset_env = librosa.onset.onset_strength(y=y, sr=sr)
        times = librosa.times_like(onset_env, sr=sr)
        thr = float(onset_env.max()) * (0.5 + 0.4 * (1 - sensitivity)) if len(onset_env) else 0
        peaks = [{"time": round(float(t), 3), "energy": round(float(e), 4)}
                 for t, e in zip(times, onset_env) if e > thr][:40]
        return {
            "bpm": round(tempo_f, 1),
            "beats": [round(float(b), 3) for b in beats],
            "onsets": [round(float(b), 3) for b in beats],
            "energy_peaks": peaks,
            "engine": "librosa",
        }
    except ImportError:
        pass  # cai para o fallback — sem quebrar

    samples, sr = _read_wav_samples(wav)
    return _fallback_beats(samples, sr, sensitivity=sensitivity)


def cut_points(beats: list[float], min_interval: float = 0.5,
               duration: float | None = None) -> list[float]:
    """Pontos de corte respeitando o intervalo mínimo entre cortes."""
    out: list[float] = []
    for b in beats:
        if not out or b - out[-1] >= min_interval:
            out.append(round(float(b), 3))
    if duration is not None and (not out or out[-1] < duration):
        out.append(round(duration, 3))
    return out
