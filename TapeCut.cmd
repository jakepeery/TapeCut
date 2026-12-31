@echo off
setlocal
pushd "%~dp0"
if not exist "lib\numpy\__init__.py" goto setup
if not exist "lib\PIL\__init__.py" goto setup
if not exist "lib\imageio_ffmpeg\__init__.py" goto setup
if not exist "lib\av\__init__.py" goto setup
goto start
:setup
echo Installing local dependencies for Python 3.12...
py -3.12 -m pip install --target lib --upgrade --only-binary=:all: -r requirements.txt
if errorlevel 1 goto failed
:start
py -3.12 src\event_first.py
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo TapeCut needs Windows Python 3.12 with Tk, pip and the py launcher.
pause
popd
exit /b 1
