@echo off
rem Everything in order: fetch new jobs, retry stuck ones, fit-check and apply, then the CAPTCHA jobs that need you, then a summary.
rem Uses `mode` in config.yaml (dry-run = fill forms but never submit; live = apply).
rem Double-click this file, or run it from Command Prompt. Extra options pass through, e.g.  go.bat --workers 6  or  go.bat --no-finish
cd /d "%~dp0"
python -m jobagent.cli go %*
echo.
pause
