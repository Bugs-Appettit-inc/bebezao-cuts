"""Separação de vocal com IA leve (MDX-Net via audio-separator + ONNX Runtime).

Por que MDX-Net e não Demucs/Spleeter: a inferência roda no
ONNX Runtime (CPU, sem GPU), bem mais leve que Demucs (torch) ou
Spleeter (TensorFlow). O modelo UVR-MDX-NET-Voc_FT baixa uma vez
(~170 MB) no primeiro uso e fica em cache.

Custo real medido nesta VM (MP3 de 100 s): ver README.
Atenção: o pacote `audio-separator` importa torch no topo, então
o torch (CPU) precisa estar instalado mesmo que a inferência MDX
não use ele — é dependência de importação, não de inferência.
Por isso ele vai SÓ no requirements-optional.txt, nunca no
requirements.txt nem no lite.
Sem audio-separator instalado, separate_vocal() levanta erro claro
e o app segue transcrevendo o mix, como antes.
"""
from __future__ import annotations

from pathlib import Path

MODEL = "UVR-MDX-NET-Voc_FT.onnx"


def separator_available() -> bool:
    """True se dá para importar o audio-separator (e o torch dele)."""
    try:
        import audio_separator  # noqa: F401
        return True
    except Exception:
        return False


def separate_vocal(mix_path: str | Path, out_dir: str | Path) -> Path:
    """Separa o vocal do mix e devolve o caminho do WAV do vocal.

    Levanta RuntimeError com mensagem clara se a lib não estiver
    instalada ou se a separação falhar — o chamador decide o fallback.
    """
    try:
        from audio_separator.separator import Separator
    except Exception as e:
        raise RuntimeError(
            "audio-separator não instalado. Rode: pip install -r requirements-optional.txt "
            "(ou deixe o checkbox 'Isolar vocal' desmarcado e o Whisper usa o mix). "
            f"Detalhe: {e}"
        ) from e
    mix_path = Path(mix_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sep = Separator(output_dir=str(out_dir), output_format="WAV")
    sep.load_model(MODEL)  # baixa o modelo só no primeiro uso
    outputs = sep.separate(str(mix_path))
    vocals = [Path(o) for o in (outputs or [])
              if "vocal" in Path(o).name.lower()]
    if not vocals:
        # Procura no diretório de saída, caso a API mude o retorno.
        vocals = [p for p in out_dir.glob("*Vocals*.wav")]
    if not vocals:
        raise RuntimeError(
            f"Separação rodou mas não achei o arquivo de vocal em {out_dir} "
            f"(saídas: {outputs}).")
    return vocals[0]
