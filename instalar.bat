@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=python"
if not defined PY goto sem_python
if exist ".venv\Scripts\python.exe" goto instalar
echo Preparando o Python. Leva uns 2 minutos, so na primeira vez...
%PY% -m venv .venv
if errorlevel 1 goto falhou
:instalar
echo Conferindo o que o bot precisa...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto falhou
".venv\Scripts\python.exe" instalar.py
goto fim
:sem_python
echo Falta o Python 3.11 ou mais novo.
echo Baixe em https://www.python.org/downloads/ e abra o arquivo baixado.
echo Se ele fizer perguntas numa janela preta, responda y e Enter em todas.
echo Se aparecer uma tela com botoes, marque "Add python.exe to PATH" e clique em Install Now.
echo Depois, abra este arquivo de novo.
goto fim
:falhou
echo Algo falhou ao preparar o Python. Confira a internet e abra este arquivo de novo.
echo Se voce abriu de dentro do ZIP, extraia a pasta primeiro.
:fim
echo.
pause
