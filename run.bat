@echo off
REM Atalho Windows: run.bat
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python run.py %*
) else (
  python run.py %*
)
