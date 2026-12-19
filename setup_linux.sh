#!/usr/bin/env bash
# Setup Linux (Debian/Ubuntu e derivados). No Termux, use setup_termux.sh.
set -e
cd "$(dirname "$0")"
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y ffmpeg python3 python3-venv
elif command -v pacman >/dev/null 2>&1; then
  sudo pacman -Sy --noconfirm ffmpeg python
elif command -v dnf >/dev/null 2>&1; then
  sudo dnf install -y ffmpeg python3
else
  echo "Instale o ffmpeg e o Python 3.10+ manualmente (ver README)."
fi
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
# Núcleo primeiro: se falhar, aborta com erro claro.
.venv/bin/pip install -r requirements.txt || { echo "ERRO: falhou a instalação do núcleo (requirements.txt). Veja o erro acima."; exit 1; }
# Opcionais com tolerância a falha (Whisper + YOLO + separação de vocal).
# No Python 3.15 o onnxruntime ainda não tem wheel (dez/2026) e o
# opcional falha — o app funciona sem ele.
if ! .venv/bin/pip install -r requirements-optional.txt; then
  echo "AVISO: os pacotes opcionais não instalaram (ex.: onnxruntime sem wheel para o seu Python)."
  echo "O app funciona sem eles: importe legendas .srt manualmente. Para ter tudo, use Python 3.12/3.13."
fi
echo "Pronto. Rode: python3 run.py   (ou: .venv/bin/python run.py)"
