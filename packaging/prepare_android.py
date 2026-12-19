"""Prepara o APK: copia o app p/ dentro do projeto Android.

Roda no workflow (e local, se quiser): copia src/, static/,
presets/ e assets/fonts p/ android/app/src/main/python/bebezao/ —
a mesma árvore que o desktop usa, sem duplicar código no repo
(a cópia é gerada e fica fora do git, ver .gitignore).
"""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DST = ROOT / "android" / "app" / "src" / "main" / "python" / "bebezao"


def main() -> None:
    if DST.exists():
        shutil.rmtree(DST)
    DST.mkdir(parents=True)
    for name in ("src", "static", "presets"):
        shutil.copytree(ROOT / name, DST / name,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "assets" / "fonts", DST / "assets" / "fonts")
    print(f"Android: app copiado p/ {DST}")


if __name__ == "__main__":
    main()
