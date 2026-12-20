@echo off
rem Unattended daily run (e.g. from Windows Task Scheduler): same steps as go.bat, in the `mode` set in config.yaml, without the hands-on CAPTCHA step.
cd /d "%~dp0"
if not exist logs mkdir logs
echo ===== %date% %time% ===== >> logs\daily.log
python -m jobagent.cli go --no-finish >> logs\daily.log 2>&1
echo done >> logs\daily.log
