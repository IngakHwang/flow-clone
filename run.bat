@echo off
cd /d %~dp0
if not exist .venv (py -3.12 -m venv .venv)
call .venv\Scripts\pip install -q -r requirements.txt
echo.
echo  * 브라우저에서 http://localhost:8010 을 여세요 (중지: Ctrl+C)
echo.
.venv\Scripts\python -m uvicorn app.main:app --port 8010
