#!/usr/bin/env bash
# Setup Termux (Android). Rode dentro do Termux.
set -e
cd "$(dirname "$0")"
pkg update -y
pkg install -y python python-pip ffmpeg
# IMPORTANTE: no Termux, NÃO rode "pip install --upgrade pip".
# O pip é gerenciado pelo pkg (pacote python-pip) e o Termux bloqueia
# a atualização dele via pip com o erro:
#   "Installing pip is forbidden, this will break the python-pip package"
# Por isso instalamos as dependências direto, sem atualizar o pip.
if ! pip install -r requirements-lite.txt; then
  echo "pip recusou instalar (ambiente gerenciado). Tentando com --break-system-packages..."
  pip install --break-system-packages -r requirements-lite.txt
fi
# Opcional com tolerância a falha (só o Whisper, modelo tiny, sem GPU).
# YOLO e separação de vocal precisam de onnxruntime/torch, que podem
# não ter wheel p/ ARM — no Termux, trate como recursos de PC.
if ! pip install --break-system-packages faster-whisper; then
  echo "AVISO: o Whisper não instalou (opcional). O app funciona sem ele: importe legendas .srt manualmente."
fi
echo "Pronto. Rode: python run.py"
echo "Depois abra http://127.0.0.1:8000 no navegador do celular."
