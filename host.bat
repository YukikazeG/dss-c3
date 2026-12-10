@echo off
REM start the game on this pc: engine, GM, and you are p1
REM   host.bat             fake LLM, 3 players
REM   host.bat real        real LLM (start DSQ.bat first)
REM   host.bat mock 2      fake LLM, only p1 and p2
cd /d %~dp0

set LLM=--llm mock
if "%1"=="real" set LLM=
set PLAYERS=p1,p2,p3
if "%2"=="1" set PLAYERS=p1
if "%2"=="2" set PLAYERS=p1,p2

REM new game every time
if exist runs\play rmdir /s /q runs\play

start "Engine" cmd /k .venv\Scripts\python engine_server.py --data runs/play --seed 1 --players %PLAYERS%
timeout /t 2 >nul
start "GM" cmd /k .venv\Scripts\python gm_server.py %LLM%
timeout /t 2 >nul

echo.
echo Players in this game: %PLAYERS%
echo The IP of this pc (give it to the other players):
ipconfig | findstr IPv4
echo Other players run:  join.bat p2 THIS_IP
echo.
.venv\Scripts\python player.py --id p1 --gms 127.0.0.1:50052 --actions 100 --human