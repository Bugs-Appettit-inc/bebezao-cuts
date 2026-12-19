# PyInstaller — executável Bebezão Cuts (Linux e Windows).
#
# Um arquivo só (onefile): Python + GUI + presets + fontes + ffmpeg/
# ffprobe embutidos (pasta bin/, baixada pelo workflow antes do
# build; sem ela, o executável usa o ffmpeg do PATH). Clique duplo
# abre o navegador na interface (run.py detecta sys.frozen).
#
# Build local:  pip install -r requirements-lite.txt pyinstaller
#               pyinstaller packaging/bebezao-cuts.spec
# Sai em dist/bebezao-cuts(.exe). Dados do usuário (output/temp/
# cache) vão p/ a pasta de dados do sistema, não p/ dentro do exe.
import os
import sys

ROOT = os.path.dirname(os.path.abspath(SPECPATH)) if 'SPECPATH' in globals() else os.getcwd()

datas = [
    (os.path.join(ROOT, 'static'), 'static'),
    (os.path.join(ROOT, 'presets'), 'presets'),
    (os.path.join(ROOT, 'assets', 'fonts'), os.path.join('assets', 'fonts')),
    (os.path.join(ROOT, 'LICENSE'), '.'),
]
# yt-dlp (importar do YouTube): os extratores são carregados
# dinamicamente — sem coletar os submódulos, o executável abriria
# sem conseguir importar. Se o yt-dlp não estiver instalado no
# build, segue sem ele (a GUI avisa na hora de importar).
try:
    from PyInstaller.utils.hooks import collect_submodules
    yt_hidden = collect_submodules('yt_dlp')
except Exception:
    yt_hidden = []

binaries = []
bin_dir = os.path.join(ROOT, 'bin')
if os.path.isdir(bin_dir):
    for name in os.listdir(bin_dir):
        binaries.append((os.path.join(bin_dir, name), 'bin'))

a = Analysis(
    [os.path.join(ROOT, 'run.py')],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        'uvicorn.logging', 'uvicorn.loops.auto', 'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets.auto', 'uvicorn.lifespan.on',
        'multipart', 'email_validator',
    ] + yt_hidden,
    excludes=['librosa', 'faster_whisper', 'whisper', 'onnxruntime',
              'torch', 'audio_separator', 'tkinter'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='bebezao-cuts',
    debug=False, strip=False, upx=False,
    console=True,  # terminal mostra logs/erros; fechar = encerrar
)
