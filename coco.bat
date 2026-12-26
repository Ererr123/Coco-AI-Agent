@echo off
rem ============================================================================
rem  Double-click to start Coco: she listens ("hey Coco") and talks, on the Windows default mic and speakers.
rem  "coco.bat --text" for typing only, "coco.bat --speak" to hear her but type, "--mic"/"--speaker" to pick devices.
rem  "coco.bat --window" opens her desktop window instead of this console (add --text for typing only).
rem    1. Checks Python, Node.js (for the notes MCP server) and the Python packages,
rem       and starts the SearXNG container for web search if Docker Desktop is running
rem    2. Starts llama-server in its own minimized window (unless it's already running)
rem    3. Waits for the model to load, then runs Coco in this window
rem    4. When you quit Coco, stops the llama-server it started (frees GPU memory)
rem ============================================================================
setlocal EnableExtensions
title Coco

rem ---- Settings. PORT must match BASE_URL in src\loop\agent.py ----
rem Qwen4-35B-A3B Heretic (refusals removed), a local file from synthetic0x/Qwen4-35B-A3B-Heretic-GGUF in
rem models\qwen4 (git-ignored). Needs a llama.cpp build with Qwen4 (b13171+). 2026-12-13: same eval score as
rem the Qwen3-30B-A3B Heretic before it (27/29), far better at long in-character answers, ~16 vs ~15 tokens/s.
rem To go back: set "MODEL=mradermacher/Qwen3-30B-A3B-Instruct-2507-Heretic-GGUF:Q4_K_M" and use -hf instead of -m.
rem To go back to Q4_K_M: set "MODEL=models\qwen4\Qwen4-35B-A3B-Heretic-Q4_K_M.gguf"
set "MODEL=models\qwen4\Qwen4-35B-A3B-Heretic-Coco-IQ4_XS.gguf"
rem Not 8080: other software grabs it at boot (here, the PEMHTTPD Apache service from EDB Postgres),
rem and llama-server then can't start.
set "PORT=8642"
rem 32k: a few web pages read while she researches overflowed 16k
set "CONTEXT=32768"
set "MAX_WAIT_SECONDS=600"
rem Only copy CPU-held weights to the GPU for reads of 512+ tokens. Below that the copy costs more than
rem it saves: short reads (a user message, a small tool result) go ~3x faster, long ones are unchanged.
set "GGML_OP_OFFLOAD_MIN_BATCH=512"
rem -np 1: one server slot. Coco has one user; with several slots a request can land on a slot
rem that doesn't hold the conversation, and the whole prompt is re-read (minutes, not seconds).
rem -fa off: flash attention is ~9x SLOWER on this GPU (RX 5700 XT, no matrix cores) once a
rem conversation is a few thousand tokens long (17 vs 162 tokens/s reading a tool result at 6.5k).
rem On Qwen4 too: 134 vs 102 tokens/s reading 7k, and the cache stays full precision.
rem Where Qwen4 lives: the small always-used part on the GPU (-ngl 99); the experts in RAM (--n-cpu-moe 40);
rem its 14 GB n-gram table (per_layer_token_embd) left on disk and read on demand (--lazy-mode on).
rem --sleep-idle-seconds: after 30 idle minutes the model unloads (7.5 GB -> 0.6 GB RAM). Waking takes ~6 s.
rem --slot-save-path: her place in the conversation is saved there after 3 quiet minutes (src/loop/agent.py
rem keep_cache) and loaded back when she wakes, instead of re-reading the whole chat (178 s for 14k tokens).
rem Outside the repo on purpose: the file is ~1 GB for a long chat, and the repo may be in OneDrive.
set "SLOTS=%LOCALAPPDATA%\coco\slots"
rem --chat-template-file: Qwen4's own template, changed so tools loaded mid-chat don't move the top of the
rem prompt (a re-read of the whole chat, 100+ s). Qwen4 only: remove it if you change MODEL.
set "LLAMA_ARGS=-m %MODEL% --jinja --chat-template-file src\loop\chat_templates\qwen4-coco.jinja -c %CONTEXT% --port %PORT% -np 1 -fa off -ngl 99 --n-cpu-moe 40 -ot per_layer_token_embd=CPU --load-mode mmap --lazy-mode on --sleep-idle-seconds 1800 --slot-save-path "%SLOTS%" --log-file logs\llama-server.log"

rem Run from the repo root, so notes\, memory.md and logs\ are the ones here
cd /d "%~dp0"
set "PYTHONUTF8=1"
rem Phase 9: a few example replies in her voice before each answer (src\loop\coco_examples.md).
rem "all" = Claude's drafts too; "ok" = only the ones marked status: ok. Switch to ok once you've reviewed them.
rem Edits to the file are picked up on her next reply, no restart needed.
if not defined COCO_EXAMPLES set "COCO_EXAMPLES=all"

rem ---- 1. Requirements ----
where python >nul 2>nul || (echo Python was not found on PATH. Install Python 3.11+ and try again. & goto :fail)
where npx >nul 2>nul || (echo Node.js was not found on PATH. Install it from https://nodejs.org and try again. & goto :fail)
python -c "import openai, mcp, webview" >nul 2>nul
if errorlevel 1 (
    echo Installing Python requirements...
    python -m pip install -r src\loop\requirements.txt || goto :fail
)

rem ---- 1a. Voice: on by default (she listens and talks, on the Windows default mic and speakers).
rem      "coco.bat --text" = typing only; "coco.bat --speak" = she talks, you type. Packages and models here ----
set "COCO_ARGS=%*"
if not defined COCO_ARGS (set "COCO_ARGS=--voice" & goto :voice_check)
echo %COCO_ARGS% | findstr /i /c:"--text" >nul && (set "COCO_ARGS=%COCO_ARGS:--text=%" & goto :voice_done)
echo %COCO_ARGS% | findstr /i /c:"--voice" /c:"--speak" >nul || set "COCO_ARGS=--voice %COCO_ARGS%"
:voice_check
python -c "import sounddevice, sherpa_onnx, soxr, kokoro_onnx, pocket_tts" >nul 2>nul
if errorlevel 1 (
    echo Installing voice requirements...
    python -m pip install -r src\loop\requirements-voice.txt || goto :voice_off
)
python tools\download_speech_models.py || goto :voice_off
goto :voice_done
rem Voice couldn't be set up: start her for typing instead of not at all
:voice_off
echo Voice is off: setting it up failed ^(see above^). Starting Coco for typing.
rem (each only while COCO_ARGS isn't empty: on an empty variable, batch keeps the ":--speak=" text literally)
if defined COCO_ARGS set "COCO_ARGS=%COCO_ARGS:--voice=%"
if defined COCO_ARGS set "COCO_ARGS=%COCO_ARGS:--speak=%"
:voice_done

rem ---- 1b. Web search (optional): the coco-searxng Docker container, see docs\mcp-setup.md ----
where docker >nul 2>nul
if errorlevel 1 goto :web_done
docker info >nul 2>nul
if errorlevel 1 (echo Web search: off - start Docker Desktop to use it. & goto :web_done)
docker start coco-searxng >nul 2>nul
if errorlevel 1 (echo Web search: off - the coco-searxng container isn't set up, see docs\mcp-setup.md. & goto :web_done)
echo Web search: on ^(SearXNG at http://127.0.0.1:8888^)
:web_done

rem ---- 2. llama-server ----
set "LLAMA_PID="
curl -s -f -o nul "http://127.0.0.1:%PORT%/health" && (echo llama-server is already running on port %PORT%. & goto :run)

set "LLAMA_SERVER="
for /d %%D in ("%~dp0llama-*") do if exist "%%D\llama-server.exe" set "LLAMA_SERVER=%%D\llama-server.exe"
if not defined LLAMA_SERVER (echo Could not find llama-server.exe. Put the llama.cpp release folder ^(llama-...-bin-win-...^) next to coco.bat. & goto :fail)

rem The port is free, or llama-server dies with "couldn't bind HTTP server socket" and Coco talks to the wrong server
set "PORT_OWNER="
for /f "delims=" %%O in ('powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if ($c) { (Get-Process -Id $c.OwningProcess).ProcessName }"') do set "PORT_OWNER=%%O"
rem A llama-server that's still loading holds the port but doesn't answer /health yet: wait for it
if /i "%PORT_OWNER%"=="llama-server" (echo llama-server is already starting on port %PORT%. Waiting for it... & goto :wait_existing)
if defined PORT_OWNER (echo Port %PORT% is already used by another program: %PORT_OWNER%. Close it, or change PORT here and BASE_URL in src\loop\agent.py. & goto :fail)

if not exist logs mkdir logs
if not exist "%SLOTS%" mkdir "%SLOTS%"
echo Starting llama-server: %MODEL%
for /f %%P in ('powershell -NoProfile -Command "(Start-Process -FilePath '%LLAMA_SERVER%' -ArgumentList '%LLAMA_ARGS%' -WindowStyle Minimized -PassThru).Id"') do set "LLAMA_PID=%%P"
if not defined LLAMA_PID (echo Could not start llama-server. & goto :fail)

rem ---- 3. Wait until the model is loaded (/health answers 200 only when ready) ----
echo Waiting for the model to load (a first run downloads it, which can take a while)...
set /a WAITED=0
:wait
curl -s -f -o nul "http://127.0.0.1:%PORT%/health" && goto :run
tasklist /fi "pid eq %LLAMA_PID%" | find "%LLAMA_PID%" >nul || (echo llama-server stopped while loading. Run it by hand to see the error: & echo   "%LLAMA_SERVER%" %LLAMA_ARGS% & goto :fail)
rem 2-second pause (ping works even when "timeout" can't, e.g. with redirected input)
ping -n 3 127.0.0.1 >nul
set /a WAITED+=2
if %WAITED% geq %MAX_WAIT_SECONDS% (echo llama-server was not ready after %MAX_WAIT_SECONDS% seconds. & goto :fail)
goto :wait

rem Someone else's llama-server (not started here, so never stopped here): wait until it's ready
:wait_existing
set /a WAITED=0
:wait_existing_loop
curl -s -f -o nul "http://127.0.0.1:%PORT%/health" && goto :run
ping -n 3 127.0.0.1 >nul
set /a WAITED+=2
if %WAITED% geq %MAX_WAIT_SECONDS% (echo llama-server was not ready after %MAX_WAIT_SECONDS% seconds. & goto :fail)
goto :wait_existing_loop

rem ---- 4. Coco ----
:run
echo.
python src\loop\agent.py %COCO_ARGS%
set "COCO_EXIT=%errorlevel%"
call :stop_llama
if not "%COCO_EXIT%"=="0" (echo. & echo Coco exited with an error. & pause)
exit /b %COCO_EXIT%

:fail
call :stop_llama
echo.
pause
exit /b 1

:stop_llama
rem Only stops a llama-server this script started, never one you started yourself
if defined LLAMA_PID (
    echo Stopping llama-server...
    taskkill /pid %LLAMA_PID% /t /f >nul 2>nul
)
exit /b 0
