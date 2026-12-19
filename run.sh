#!/usr/bin/env bash
# Atalho Linux/Termux: ./run.sh
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then exec .venv/bin/python run.py "$@"; fi
exec python3 run.py "$@"
