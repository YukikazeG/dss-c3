@echo off
REM start the game on this pc: engine, GM, and you are p1
REM there are always 3 players, the places that are not human are bots (NPC)
REM   host.bat               fake LLM, only you, p2 and p3 are bots
REM   host.bat real          real LLM (start DSQ.bat first), p2 and p3 are bots
REM   host.bat real 2        real LLM, you and one more human (p2), p3 is a bot
REM   host.bat mock 3        fake LLM, 3 humans, no bots
cd /d %~dp0

set LLM=--llm mock
if "%1"=="real" set LLM=
set HUMANS=1
if not "%2"=="" set HUMANS=%2

REM new game every time
if exist runs\play rmdir /s /q runs\play

start "Engine" cmd /k .venv\Scripts\python engine_server.py --data runs/play --seed 1 --players p1,p2,p3
timeout /t 2 >nul
start "GM" cmd /k .venv\Scripts\python gm_server.py %LLM%
timeout /t 2 >nul

REM bots for the places that are not human
if %HUMANS% LSS 2 start "NPC p2" cmd /k .venv\Scripts\python player.py --id p2 --gms 127.0.0.1:50052 --actions 100
if %HUMANS% LSS 3 start "NPC p3" cmd /k .venv\Scripts\python player.py --id p3 --gms 127.0.0.1:50052 --actions 100

echo.
echo Humans: %HUMANS% of 3, the others are bots
echo The IP of this pc (give it to the other players):
ipconfig | findstr IPv4
if %HUMANS% GEQ 2 echo Other players run:  joint.bat p2 THIS_IP
if %HUMANS% GEQ 3 echo                     joint.bat p3 THIS_IP
echo.
.venv\Scripts\python player.py --id p1 --gms 127.0.0.1:50052 --actions 100 --human
