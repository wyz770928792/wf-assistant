@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 goto :alt
start "" pythonw "%~dp0bot.py"
exit /b

:alt
if exist "C:\Users\77092\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe" goto :usealt
start "" python "%~dp0bot.py"
exit /b

:usealt
start "" "C:\Users\77092\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe" "%~dp0bot.py"
exit /b
