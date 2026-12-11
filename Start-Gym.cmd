@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  python -m venv .venv || goto failed
)
.venv\Scripts\python.exe -c "import fastapi,requests,uvicorn,sqlalchemy,win32crypt,pystray,cryptography,qrcode,ddddocr,tzdata,multipart" >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python.exe -m ensurepip
  .venv\Scripts\python.exe -m pip install -r requirements.txt || goto failed
)
if not exist dist\index.html (
  call npm.cmd ci || goto failed
  call npm.cmd run build || goto failed
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0launch.py"
exit /b 0
:failed
echo BUPT GYM setup failed. Check Python 3.12, Node.js and network.
pause
exit /b 1
