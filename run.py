"""Ponto de entrada: python run.py [--host 127.0.0.1] [--port 8000]

Abre a GUI em http://127.0.0.1:8000. Se o ffmpeg não estiver
instalado, avisa aqui no terminal (e a GUI também mostra o erro).
"""
from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.utils import tools_status  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1",
                    help="127.0.0.1 = só este aparelho; 0.0.0.0 = rede local (cuidado)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true",
                    help="não abrir o navegador (o executável abre sozinho)")
    args = ap.parse_args()

    st = tools_status()
    print("Bebezão Cuts — 100% local")
    print(f"  ffmpeg:  {st['ffmpeg'] or 'NÃO ENCONTRADO — instale o ffmpeg (ver README)'}")
    print(f"  ffprobe: {st['ffprobe'] or 'NÃO ENCONTRADO'}")
    print(f"  Whisper: {st['whisper'] or 'não instalado (opcional — importe legendas manualmente)'}")
    print(f"  Batida:  {st['beat_engine']}")
    if not st["ffmpeg_ok"]:
        print("  AVISO: sem ffmpeg não dá para analisar nem renderizar.")
    print(f"\n  Abra no navegador: http://{args.host}:{args.port}\n")
    # Executável (PyInstaller): clique duplo abre a interface sozinho.
    if getattr(sys, "frozen", False) and not args.no_browser:
        threading.Timer(1.2, webbrowser.open,
                        args=(f"http://127.0.0.1:{args.port}",)).start()

    import uvicorn
    from src.app import app
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
