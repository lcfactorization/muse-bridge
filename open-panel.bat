@echo off
chcp 65001 >nul
rem Reopen the control panel. Safe to run anytime: starts the resident
rem controller if it is not running yet, then opens the HTML page.
call "%~dp0start.bat"
