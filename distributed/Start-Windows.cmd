@echo off
cd /d "%~dp0"
python -B -X utf8 real_node.py
if errorlevel 1 pause
