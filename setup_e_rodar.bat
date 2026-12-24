@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

:: Auto-elevate to Administrator if not already elevated
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Solicitando permissao de Administrador...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

:: 1. Find 32-bit Python
set "PY32="
for /f "delims=" %%P in ('where py 2^>nul') do (
    for /f "tokens=1" %%V in ('py --list 2^>nul ^| findstr /r "\-32$"') do (
        for /f "delims=" %%E in ('py %%V -c "import sys; print(sys.executable)" 2^>nul') do set "PY32=%%E"
    )
)
if not defined PY32 (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python*-32" "C:\Program Files (x86)\Python*" "C:\Python*-32") do (
        if exist "%%D\python.exe" set "PY32=%%D\python.exe"
    )
)
if not defined PY32 (
    echo [ERRO] Python 32-bit nao encontrado. Instale o Python 3.12+ 32-bit e tente novamente.
    pause
    exit /b 1
)
echo [OK] Python 32-bit: "%PY32%"

:: 2. Ensure pefile is installed
"%PY32%" -c "import pefile" >nul 2>&1
if %errorlevel% neq 0 (
    echo Instalando pefile...
    "%PY32%" -m pip install pefile
)

:: 3. Ensure Voicemeeter8Setup.exe is next to the script
if not exist "Voicemeeter8Setup.exe" (
    if exist "C:\Program Files (x86)\VB\Voicemeeter\Voicemeeter8Setup.exe" (
        copy /y "C:\Program Files (x86)\VB\Voicemeeter\Voicemeeter8Setup.exe" "Voicemeeter8Setup.exe" >nul
    ) else if exist "C:\Program Files\VB\Voicemeeter\Voicemeeter8Setup.exe" (
        copy /y "C:\Program Files\VB\Voicemeeter\Voicemeeter8Setup.exe" "Voicemeeter8Setup.exe" >nul
    )
)
if not exist "Voicemeeter8Setup.exe" (
    echo [ERRO] Voicemeeter8Setup.exe nao encontrado na pasta nem em Program Files.
    pause
    exit /b 1
)

:: 4. Apply fresh key to registry
echo Gravando nova data no Registro...
"%PY32%" voicemeeter_autostart.py --fresh
echo.
type voicemeeter_autostart.log | findstr /r "OK FAIL"
echo.
echo Concluido! Reinicie o Voicemeeter Potato.
pause
