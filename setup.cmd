@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "RESULT=1"
set "PAUSE_AT_END=1"
if /i "%~1"=="--no-pause" set "PAUSE_AT_END="
pushd "%~dp0" || goto :finish
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PY=.venv\Scripts\python.exe"
set "CHECK=import sys,struct; sys.exit(0 if sys.version_info >= (3,11) and struct.calcsize('P') == 8 else 1)"

echo ==================================================
echo   ReviewTrans Studio - Cai dat tren Windows
echo ==================================================
if not exist "requirements.txt" goto :missing_files
if not exist "main.py" goto :missing_files
if not exist "run.vbs" goto :missing_files

echo [1/4] Kiem tra Python 64-bit va moi truong .venv...
if exist ".venv" goto :validate
set "BASE="
call :probe py -3.11
if not defined BASE call :probe "%LocalAppData%\Programs\Python\Python311\python.exe"
if not defined BASE call :probe py -3
if not defined BASE call :probe python
if not defined BASE goto :no_python
echo       Tao moi truong rieng trong .venv ...
%BASE% -I -m venv ".venv"
if errorlevel 1 goto :bad_venv

:validate
if not exist ".venv\pyvenv.cfg" goto :bad_venv
if not exist ".venv\Scripts\pythonw.exe" goto :bad_venv
"%PY%" -I -c "%CHECK%" >nul 2>&1
if errorlevel 1 goto :bad_venv
"%PY%" --version

echo [2/4] Cai cac thu vien trong requirements.txt ...
"%PY%" -m pip --version >nul 2>&1
if errorlevel 1 (
    "%PY%" -m ensurepip --upgrade
    if errorlevel 1 goto :pip_error
)
"%PY%" -m pip --require-virtualenv install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :pip_error

echo [3/4] Kiem tra tinh tuong thich cua cac thu vien ...
"%PY%" -m pip check
if errorlevel 1 goto :pip_error

echo [4/4] Kiem tra cac thanh phan cua ReviewTrans Studio ...
"%PY%" main.py --self-check ".venv\setup-check.json"
if errorlevel 1 (
    echo LOI: Khong nap duoc ung dung. Xem .venv\setup-check.json va thong bao phia tren.
    goto :done
)
echo.
echo CAI DAT THANH CONG. Nhan dup run.vbs de mo ung dung.
echo Trong muc Tai nguyen:
echo   - Tai FFmpeg + FFprobe de xu ly video va xuat MP3.
echo   - Ket noi kho model bang token Hugging Face co quyen doc
echo     de tai Piper, giong doc va bo nhan dang khi can.
set "RESULT=0"
goto :done

:probe
%* -I -c "%CHECK%" >nul 2>&1
if not errorlevel 1 set BASE=%*
exit /b 0

:no_python
echo LOI: Can Python 3.11 tro len, ban 64-bit. Khuyen dung Python 3.11.
echo Tai tai https://www.python.org/downloads/windows/ va chon Add Python to PATH.
echo Sau do mo lai setup.cmd.
goto :done

:bad_venv
echo LOI: Khong tao hoac su dung duoc .venv. Kiem tra Python 64-bit va quyen ghi.
echo Neu .venv cu bi hong, dong app, doi ten thu muc .venv roi chay lai setup.cmd.
goto :done

:missing_files
echo LOI: Thieu tep du an. Hay clone day du repo va de setup.cmd canh main.py.
goto :done

:pip_error
echo LOI: Kiem tra ket noi Internet va thong bao cua pip phia tren, roi chay lai setup.cmd.

:done
popd
:finish
if defined PAUSE_AT_END pause
exit /b %RESULT%
