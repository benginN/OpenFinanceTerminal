@echo off
rem Starts the terminal: double-click this file. Looks for Python 3.9+; if there is none, offers to download a portable Python into this folder only (runtime\).
rem Nothing is installed on the computer. Closing the window stops the program. To pick a Python, first: set BT_PYTHON=C:\path\python.exe
rem Eski adi baslat.bat bu dosyayi cagirir. Iletiler Ingilizce; Windows'un bolge bicimi Turkceyse Turkce.
setlocal EnableExtensions
rem pushd ag klasorunde (\\bilgisayar\paylasim) de calisir: gecici bir surucu harfi baglar
pushd "%~dp0"
set "TR="
reg query "HKCU\Control Panel\International" /v LocaleName 2>nul | findstr /i /c:"tr-" >nul && set "TR=1"
if /i "%BT_LANG%"=="tr" set "TR=1"
if /i "%BT_LANG%"=="en" set "TR="
if not exist "bt\__main__.py" goto eksik
chcp 65001 >nul 2>nul
set "PYTHONUTF8=1"
rem Yeni "py" araci, Python yokken sormadan kurmaya kalkmasin
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "SURUM=3.13.18"
set "TARIH=20261215"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" (
  set "TUR=aarch64-pc-windows-msvc"
  set "OZET=5c4f730b340221d5513ca9f6490d85e987b7ea295287534bd03a5b4712e0b6db"
) else (
  set "TUR=x86_64-pc-windows-msvc"
  set "OZET=8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932"
)
set "PY="
call :bul
if defined PY goto calistir

echo.
call :yaz "No suitable Python was found on this computer (3.9 or newer is needed)." "Bu bilgisayarda uygun bir Python bulunamadi (3.9 ya da yenisi gerekiyor)."
set "SORU=Download a portable Python %SURUM% (about 22 MB) into this folder? [Y/n] "
if defined TR set "SORU=Tasinabilir Python %SURUM% (yaklasik 22 MB) bu klasore indirilsin mi? [E/h] "
set "Y=Y"
set /p "Y=%SORU%"
if /i "%Y%"=="h" goto yok
if /i "%Y%"=="n" goto yok
set "D=runtime\%TUR%"
if not exist "%D%" mkdir "%D%" 2>nul
if not exist "%D%" goto yazilamaz
set "URL=https://github.com/astral-sh/python-build-standalone/releases/download/%TARIH%/cpython-%SURUM%%%2B%TARIH%-%TUR%-install_only_stripped.tar.gz"
curl.exe -fL --retry 3 -o "%D%\python.tar.gz" "%URL%"
if errorlevel 1 goto inmedi
certutil -hashfile "%D%\python.tar.gz" SHA256 | findstr /i /c:"%OZET%" >nul
if errorlevel 1 goto ozet
tar.exe -xzf "%D%\python.tar.gz" -C "%D%"
del "%D%\python.tar.gz"
call :bul
if not defined PY goto yok

:calistir
if defined BT_DENEME goto goster
rem call: python.bat ile calisan araclarda (pyenv-win) buraya geri donulsun
call %PY% -m bt %*
set "KOD=%ERRORLEVEL%"
if not "%KOD%"=="0" pause
popd
exit /b %KOD%

:goster
echo %PY%
popd
exit /b 0

:eksik
echo.
call :yaz "The program files were not found. You may be running this from inside the zip file." "Program dosyalari bulunamadi. Zip dosyasini acmadan calistirmis olabilirsin."
call :yaz "Right-click the zip, choose Extract All, then run start.bat in the folder that opens." "Zip dosyasina sag tikla, Tumunu ayikla de, sonra acilan klasordeki start.bat dosyasini calistir."
pause
popd
exit /b 1

:yazilamaz
echo.
call :yaz "This folder cannot be written to. Copy it into one of your own folders, such as Documents, and run it from there." "Bu klasore yazilamiyor. Klasoru Belgeler gibi kendi klasorlerinden birine kopyalayip oradan calistir."
pause
popd
exit /b 1

:inmedi
call :yaz "The download failed. Check your internet connection and try again." "Indirilemedi. Internet baglantini denetleyip yeniden dene."
goto yok

:ozet
del "%D%\python.tar.gz"
call :yaz "The checksum of the downloaded file did not match, so it was deleted. Try again." "Inen dosyanin ozeti beklenenle uyusmadi; dosya silindi. Yeniden dene."

:yok
echo.
call :yaz "The terminal could not be started. You can install Python 3.9 or newer from python.org and try again." "Terminal baslatilamadi. python.org adresinden Python 3.9 ya da yenisini kurup yeniden deneyebilirsin."
pause
popd
exit /b 1

:bul
if defined BT_PYTHON call :dene "%BT_PYTHON:"=%"
if defined BT_PYTHON if not defined PY call :yaz "BT_PYTHON cannot be used or is older than 3.9; looking for another Python." "BT_PYTHON kullanilamiyor ya da 3.9'dan eski; baska bir Python araniyor."
if not defined PY if exist "runtime\%TUR%\python\python.exe" call :dene "runtime\%TUR%\python\python.exe"
if not defined PY call :dene py -3
if not defined PY call :dene python
if not defined PY call :dene python3
exit /b 0

:dene
call %* -c "import sys, sqlite3, ssl; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 set PY=%*
exit /b 0

rem Blok degil goto: metindeki ayrac bir if blogunu erken kapatirdi
:yaz
if defined TR goto yaztr
echo %~1
exit /b 0
:yaztr
echo %~2
exit /b 0
