@echo off
setlocal
set "semPausa="
if not "%~1"=="" for %%A in (%*) do if /I "%%~A"=="-NoPause" set "semPausa=1"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0VIctory.ps1" %*
set "resultado=%ERRORLEVEL%"
if not "%resultado%"=="0" if not defined semPausa pause
exit /b %resultado%
