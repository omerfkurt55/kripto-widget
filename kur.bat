@echo off
setlocal
rem ------------------------------------------------------------------
rem  Kripto Widget kurulumu
rem    kur.bat         -> Python'u kontrol eder, acilista baslatma
rem                       kisayolunu olusturur, widget'i baslatir
rem    kur.bat kaldir  -> acilis kisayolunu siler, widget'i kapatir
rem ------------------------------------------------------------------
cd /d "%~dp0"
set "SCRIPT=%~dp0kripto_widget.pyw"
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Kripto Widget.lnk"

if /i "%~1"=="kaldir" goto :kaldir

echo.
echo === Kripto Widget kurulumu ===
echo.

if not exist "%SCRIPT%" (
    echo [HATA] kripto_widget.pyw bu klasorde bulunamadi:
    echo        %~dp0
    goto :hata
)

rem --- Python'u bul (once py launcher, sonra PATH'teki python) ---
set "PY="
py -3 -c "import sys" >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python -c "import sys" >nul 2>&1 && set "PY=python"
)
if not defined PY call :yerel_python
if not defined PY call :python_kur
if not defined PY (
    echo [HATA] Python bulunamadi.
    echo        https://www.python.org/downloads/ adresinden Python 3 kurun.
    echo        Kurulumda "Add python.exe to PATH" kutusunu isaretleyin.
    goto :hata
)

rem --- tkinter var mi ---
%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo [HATA] Python kurulu ama tkinter yok.
    echo        Python kurulumunu "Modify" ile acip "tcl/tk and IDLE" secenegini isaretleyin.
    goto :hata
)

rem --- pythonw.exe yolu (konsol penceresi acmadan calistirmak icin) ---
for /f "delims=" %%i in ('call %PY% -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))"') do set "PYW=%%i"
if not exist "%PYW%" (
    echo [HATA] pythonw.exe bulunamadi: %PYW%
    goto :hata
)
echo [OK] Python: %PYW%

if not exist "%~dp0.env" (
    echo [BILGI] API anahtari girilmemis: fiyatlar calisir. Pozisyon icin widget'a sag tik ^> "API anahtarlari".
)

rem --- acilista baslatma kisayolu ---
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);" ^
  "$s.TargetPath=$env:PYW; $s.Arguments='\"'+$env:SCRIPT+'\"';" ^
  "$s.WorkingDirectory=(Split-Path $env:SCRIPT); $s.Description='Mini kripto takip widget'; $s.Save()"
if not exist "%LNK%" (
    echo [HATA] Acilis kisayolu olusturulamadi.
    goto :hata
)
echo [OK] Bilgisayar acilinca otomatik baslayacak.

rem --- calisan eski widget'i kapat, yenisini baslat ---
call :durdur
start "" "%PYW%" "%SCRIPT%"
echo [OK] Widget baslatildi (ekranin sag ust kosesi).
echo.
echo Kaldirmak icin:  kur.bat kaldir
echo.
pause
exit /b 0

:kaldir
echo.
if exist "%LNK%" (
    del "%LNK%"
    echo [OK] Acilis kisayolu silindi.
) else (
    echo [BILGI] Acilis kisayolu zaten yok.
)
call :durdur
echo [OK] Widget kapatildi. Dosyalar silinmedi.
echo.
pause
exit /b 0

:python_kur
rem --- Python yoksa sorarak winget ile kur (kullanici kapsami, yonetici izni gerekmez) ---
where winget >nul 2>&1
if errorlevel 1 exit /b 0
echo Bu bilgisayarda Python yok. Widget icin Python 3 gerekli (~30 MB, internetten).
choice /c EH /n /m "Python simdi kurulsun mu? (E/H): "
if errorlevel 2 exit /b 0
echo Python kuruluyor, 1-2 dakika surebilir...
winget install -e --id Python.Python.3.14 --scope user --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 winget install -e --id Python.Python.3.13 --scope user --silent --accept-package-agreements --accept-source-agreements
rem yeni kurulan Python bu pencerenin PATH'inde yok; klasorden bul
call :yerel_python
if defined PY echo [OK] Python kuruldu.
exit /b 0

:yerel_python
rem --- PATH'te olmayan ama kurulu Python'u bilinen klasorlerde ara (en yeni surum sona kalir) ---
for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do (
    if exist "%%~d\python.exe" set PY="%%~d\python.exe"
)
exit /b 0

:durdur
powershell -NoProfile -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name like 'python%%'\" | Where-Object { $_.CommandLine -like '*kripto_widget.pyw*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>&1
exit /b 0

:hata
echo.
pause
exit /b 1
