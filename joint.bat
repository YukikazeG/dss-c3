@echo off
REM join a game that runs on another pc
REM   join.bat p2 192.168.1.30
cd /d %~dp0

if "%2"=="" (
    echo usage: join.bat p2 HOST_IP
    exit /b 1
)
.venv\Scripts\python player.py --id %1 --engine %2:50051 --gms %2:50052 --actions 100 --human