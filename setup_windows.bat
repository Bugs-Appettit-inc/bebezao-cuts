@echo off
REM Setup Windows. Antes: instale Python 3.12 ou 3.13 (python.org, marque "Add to PATH")
REM e o ffmpeg (https://www.gyan.dev/ffmpeg/builds/) com a pasta bin no PATH.
REM No Python 3.15 o onnxruntime ainda não tem wheel (dez/2026): Whisper, YOLO e
REM separação de vocal ficam indisponíveis — o app funciona mesmo assim.
python -m venv .venv
.venv\Scripts\pip install --upgrade pip
REM Núcleo primeiro: se falhar, aborta com erro claro.
.venv\Scripts\pip install -r requirements.txt
if errorlevel 1 (
  echo ERRO: falhou a instalação do núcleo (requirements.txt). Veja o erro acima e tente de novo.
  pause
  exit /b 1
)
echo Núcleo instalado. Tentando os pacotes opcionais (Whisper + YOLO + separação de vocal)...
.venv\Scripts\pip install -r requirements-optional.txt || echo AVISO: os pacotes opcionais não instalaram (ex.: onnxruntime sem wheel para o seu Python). O app funciona sem eles - importe legendas .srt manualmente. Para ter tudo, instale o Python 3.13 e rode este setup de novo.
echo Pronto. Rode: python run.py
pause
