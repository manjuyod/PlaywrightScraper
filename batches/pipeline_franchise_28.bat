@echo off
setlocal
pushd "%~dp0.." || exit /b 1
call "%~dp0pipeline_franchise.bat" 28
if not errorlevel 1 uv run -m scraper.agenda --franchise-id 28
set "RESULT=%errorlevel%"
popd
exit /b %RESULT%
