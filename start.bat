@echo off
cd /d "%~dp0"
where py >nul 2>&1 && (
  py -3 serve.py --port 8756
  goto done
)
python serve.py --port 8756
:done
pause
