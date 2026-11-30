@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1

set "ROOT=%~dp0"
set "APP=%ROOT%launcher\app.py"
set "REQ=%ROOT%launcher\requirements.txt"

if not exist "%APP%" (
    echo [ERRO] Arquivo "%APP%" nao encontrado.
    echo Se voce abriu este arquivo direto dentro de um ZIP, extraia a pasta primeiro.
    pause
    exit /b 1
)

if exist "%ROOT%assets\victory-deck.ico" if exist "%ROOT%ferramentas\criar-atalho.ps1" (
    powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%ROOT%ferramentas\criar-atalho.ps1" -Root "%ROOT%" >nul 2>&1
)

set "PY_EXE="
call :find_python

if not defined PY_EXE (
    echo.
    echo [INFO] Python 3.9+ com Tkinter nao foi encontrado neste PC.
    echo        ^(No Windows, o comando "python" pode ser apenas um atalho vazio da Microsoft Store.^)
    echo [INFO] Baixando e instalando Python 3.12.8 oficial automaticamente ^(~26 MB^)...
    echo        Aguarde alguns segundos, nenhuma acao necessaria...
    echo.

    set "PY_INST=%TEMP%\python-3.12.8-amd64.exe"
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference = 'SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $env:PY_INST"
    if errorlevel 1 (
        echo [ERRO] Nao foi possivel baixar o instalador do Python automaticamente.
        echo Instale manualmente em https://www.python.org/downloads/ marcando "Add python.exe to PATH".
        pause
        exit /b 1
    )

    echo [INFO] Instalando Python 3.12.8 ^(modo silencioso, sem precisar de administrador^)...
    start "" /wait "!PY_INST!" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_tcltk=1 Include_launcher=1 Include_test=0 Include_doc=0
    del /q "!PY_INST!" >nul 2>&1

    call :find_python
    if not defined PY_EXE (
        echo [ERRO] Python foi instalado, mas nao foi localizado automaticamente.
        echo Feche esta janela e abra Iniciar-Victory-Deck.cmd novamente.
        pause
        exit /b 1
    )
    echo [OK] Python pronto: !PY_EXE!
)

"!PY_EXE!" -c "import PIL" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Instalando dependencia grafica do VIctory Engine Deck ^(Pillow^)...
    "!PY_EXE!" -m pip --version >nul 2>&1
    if errorlevel 1 (
        "!PY_EXE!" -m ensurepip --upgrade >nul 2>&1
    )
    "!PY_EXE!" -m pip install --upgrade --prefer-binary --disable-pip-version-check -r "%REQ%"
    if errorlevel 1 (
        echo [INFO] Tentando instalacao no perfil do usuario ^(--user^)...
        "!PY_EXE!" -m pip install --user --upgrade --prefer-binary --disable-pip-version-check -r "%REQ%"
    )
    "!PY_EXE!" -c "import PIL" >nul 2>&1
    if errorlevel 1 (
        echo [ERRO] Falha ao instalar Pillow com "!PY_EXE!".
        echo Verifique sua conexao com a internet e tente novamente.
        pause
        exit /b 1
    )
)

set "PYW_EXE="
for %%I in ("!PY_EXE!") do (
    if exist "%%~dpIpythonw.exe" set "PYW_EXE=%%~dpIpythonw.exe"
)

if defined PYW_EXE (
    start "" "!PYW_EXE!" "%APP%"
) else (
    start "" "!PY_EXE!" "%APP%"
)
exit /b 0

:find_python
:: 1. Tenta o Python Launcher oficial (py -3), funciona mesmo sem Python no PATH
where py.exe >nul 2>&1
if not errorlevel 1 (
    set "PY_TMP=%TEMP%\victory_py_launcher.txt"
    del /q "!PY_TMP!" >nul 2>&1
    py -3 -c "import sys; print(sys.executable)" >"!PY_TMP!" 2>nul
    if exist "!PY_TMP!" (
        set "PY_FROM_LAUNCHER="
        set /p PY_FROM_LAUNCHER=<"!PY_TMP!"
        del /q "!PY_TMP!" >nul 2>&1
        if defined PY_FROM_LAUNCHER call :try_py "!PY_FROM_LAUNCHER!"
        if defined PY_EXE exit /b 0
    )
)

:: 2. Tenta cada python.exe no PATH (validando de verdade para ignorar o stub vazio WindowsApps)
for /f "delims=" %%P in ('where python.exe 2^>nul') do (
    call :try_py "%%~P"
    if defined PY_EXE exit /b 0
)

:: 3. Procura diretamente nas pastas padrao de instalacao do Python no Windows
for %%V in (315 314 313 312 311 310 39) do (
    call :try_py "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
    if defined PY_EXE exit /b 0
    call :try_py "%ProgramFiles%\Python%%V\python.exe"
    if defined PY_EXE exit /b 0
    call :try_py "C:\Python%%V\python.exe"
    if defined PY_EXE exit /b 0
)
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do (
    call :try_py "%%~fD\python.exe"
    if defined PY_EXE exit /b 0
)
exit /b 0

:try_py
set "CAND=%~1"
if not exist "%CAND%" exit /b 0
set "PROBE_TMP=%TEMP%\victory_py_probe.txt"
del /q "%PROBE_TMP%" >nul 2>&1
"%CAND%" -c "import sys, tkinter; print('DECK_PY_OK=' + sys.executable if sys.version_info >= (3, 9) else '')" >"%PROBE_TMP%" 2>nul
if not exist "%PROBE_TMP%" exit /b 0
set "PROBE_OUT="
set /p PROBE_OUT=<"%PROBE_TMP%"
del /q "%PROBE_TMP%" >nul 2>&1
if "!PROBE_OUT:~0,11!"=="DECK_PY_OK=" (
    set "REAL_PY=!PROBE_OUT:~11!"
    if exist "!REAL_PY!" set "PY_EXE=!REAL_PY!"
)
exit /b 0
