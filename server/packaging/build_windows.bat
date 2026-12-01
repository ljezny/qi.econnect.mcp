@echo off
rem Build the Windows release of the QI MCP server.
rem Needs: 64-bit Python 3.12 (py launcher, or set PYTHON=C:\path\to\python.exe),
rem        MinGW-w64 gcc on PATH (x86_64-w64-mingw32-gcc or gcc) unless bridge\qi-bridge.exe exists.
rem Optional: set ECONNECT_SRC=<folder with EConnect.dll + libcrypto-3-x64.dll + libssl-3-x64.dll>
rem           to copy them into the release folder.
setlocal
cd /d "%~dp0.."
if "%PYTHON%"=="" set PYTHON=py -3.12

rem 1) qi-bridge.exe
where x86_64-w64-mingw32-gcc >nul 2>nul && set CC=x86_64-w64-mingw32-gcc
if "%CC%"=="" where gcc >nul 2>nul && set CC=gcc
if not "%CC%"=="" (
  %CC% -O2 -Wall -municode -o bridge\qi-bridge.exe bridge\qi-bridge.c || exit /b 1
)
if not exist bridge\qi-bridge.exe (
  echo bridge\qi-bridge.exe is missing and no MinGW gcc was found.
  exit /b 1
)

rem 2) venv + dependencies + PyInstaller
if not exist .venv-win (
  %PYTHON% -m venv .venv-win || exit /b 1
)
call .venv-win\Scripts\activate.bat || exit /b 1
python -m pip install --upgrade pip || exit /b 1
python -m pip install -r requirements.txt "pyinstaller>=6.10,<7" || exit /b 1
pyinstaller --noconfirm --clean --distpath dist --workpath build packaging\qi-mcp.spec || exit /b 1

rem 3) release folder: qi-mcp.exe, setup.bat, README-windows.txt, econnect\
if exist release rmdir /s /q release
mkdir release\econnect || exit /b 1
copy /y dist\qi-mcp.exe release\ >nul || exit /b 1
copy /y packaging\setup.bat release\ >nul || exit /b 1
copy /y packaging\README-windows.txt release\ >nul || exit /b 1
if not "%ECONNECT_SRC%"=="" (
  copy /y "%ECONNECT_SRC%\EConnect.dll" release\econnect\ >nul || exit /b 1
  copy /y "%ECONNECT_SRC%\libcrypto-3-x64.dll" release\econnect\ >nul || exit /b 1
  copy /y "%ECONNECT_SRC%\libssl-3-x64.dll" release\econnect\ >nul || exit /b 1
)
echo.
echo Built: %CD%\dist\qi-mcp.exe
echo Release folder: %CD%\release
endlocal
