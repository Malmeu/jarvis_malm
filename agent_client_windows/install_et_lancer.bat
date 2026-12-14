@echo off
title Client Audio JARVIS - Poste Agent Windows
echo ====================================================
echo   JARVIS - Installation et lancement ecoute audio
echo ====================================================
echo.

if not exist "%~dp0jarvis_audio_agent.py" (
    echo [ERREUR] Le fichier "jarvis_audio_agent.py" est introuvable dans ce dossier :
    echo   %~dp0
    echo.
    echo Copiez le dossier COMPLET "agent_client_windows" (avec jarvis_audio_agent.py
    echo et install_et_lancer.bat ensemble dans le meme dossier) puis relancez.
    echo.
    pause
    exit /b 1
)

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERREUR] Python n'est pas installe sur ce PC.
    echo Telechargez Python 3.11+ sur https://www.python.org/downloads/
    pause
    exit /b 1
)

echo Installation des dependances (pyaudiowpatch, numpy, websockets)...
python -m pip install pyaudiowpatch numpy websockets
if errorlevel 1 (
    echo.
    echo [ERREUR] L'installation des paquets a echoue.
    pause
    exit /b 1
)

echo.
echo Lancement du client audio vers le Mac JARVIS...
python "%~dp0jarvis_audio_agent.py"
pause
