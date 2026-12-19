"""Entrada Android (Chaquopy): sobe o Bebezão Cuts em 127.0.0.1:8000.

O workflow copia src/, static/, presets/ e assets/fonts p/ a pasta
`bebezao/` ao lado deste arquivo (packaging/prepare_android.py) — é
o mesmo código do desktop, sem fork. Os dados graváveis (output,
temp, cache, fontes enviadas) vão p/ o filesDir do app; ffmpeg e
ffprobe são os binários nativos embutidos no APK (jniLibs), passados
por FFMPEG_BIN/FFPROBE_BIN.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

_started = False


def start(files_dir: str, native_lib_dir: str) -> None:
    global _started
    if _started:
        return
    _started = True
    here = Path(__file__).resolve().parent
    app_root = here / "bebezao"
    sys.path.insert(0, str(app_root))
    os.environ["BEBEZAO_DATA_DIR"] = str(Path(files_dir) / "bebezao-cuts")
    for name, env in (("libffmpeg.so", "FFMPEG_BIN"),
                      ("libffprobe.so", "FFPROBE_BIN")):
        candidate = Path(native_lib_dir) / name
        if candidate.exists():
            os.environ[env] = str(candidate)

    def serve() -> None:
        import uvicorn
        from src.app import app
        uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")

    threading.Thread(target=serve, daemon=True, name="bebezao-server").start()
