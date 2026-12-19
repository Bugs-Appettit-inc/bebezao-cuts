"""Whisper local (faster-whisper, com fallback para openai-whisper).

- Modelo padrão: "tiny" (leve, roda sem GPU — ideal p/ Termux).
  A GUI permite trocar para base/small/medium.
- Transcreve em chunks por segmento (o faster-whisper já segmenta),
  com timestamps por segmento e, quando possível, por palavra.
- Se nenhum Whisper estiver instalado, levanta um erro CLARO
  (a GUI mostra como instalar) em vez de fingir que transcreveu.
"""
from __future__ import annotations

from pathlib import Path


def whisper_available() -> str | None:
    try:
        import faster_whisper  # noqa: F401
        return "faster-whisper"
    except Exception:
        pass
    try:
        import whisper  # noqa: F401
        return "openai-whisper"
    except Exception:
        return None


def transcribe(wav_path: str | Path, model: str = "tiny",
               language: str | None = None,
               word_timestamps: bool = True,
               initial_prompt: str | None = None) -> list[dict]:
    # initial_prompt: dica de texto (ex.: a letra pronta). Ajuda
    # muito em voz cantada/autotune, onde sem dica o Whisper pode
    # não reconhecer palavra nenhuma.
    """Transcreve e devolve [{'start','end','text','words':[...]}]."""
    backend = whisper_available()
    if backend is None:
        raise RuntimeError(
            "Whisper não instalado. Instale com: "
            "pip install faster-whisper  (ou: pip install openai-whisper)")
    wav_path = str(wav_path)
    segments: list[dict] = []

    if backend == "faster-whisper":
        from faster_whisper import WhisperModel
        # CPU, int8: leve e rápido sem GPU.
        m = WhisperModel(model, device="cpu", compute_type="int8")
        segs, _info = m.transcribe(wav_path, language=language,
                                   word_timestamps=word_timestamps,
                                   vad_filter=initial_prompt is None,
                                   initial_prompt=initial_prompt)
        for s in segs:
            words = []
            if word_timestamps and getattr(s, "words", None):
                words = [{"start": round(w.start, 3), "end": round(w.end, 3),
                          "text": w.word} for w in s.words]
            segments.append({"start": round(s.start, 3), "end": round(s.end, 3),
                             "text": s.text.strip(), "words": words})
        return segments

    # Fallback: openai-whisper
    import whisper as openai_whisper
    m = openai_whisper.load_model(model, device="cpu")
    result = m.transcribe(wav_path, language=language, word_timestamps=word_timestamps,
                          initial_prompt=initial_prompt)
    for s in result.get("segments", []):
        words = []
        if word_timestamps:
            words = [{"start": round(w["start"], 3), "end": round(w["end"], 3),
                      "text": w["word"]} for w in s.get("words", [])]
        segments.append({"start": round(s["start"], 3), "end": round(s["end"], 3),
                         "text": s["text"].strip(), "words": words})
    return segments
