@echo off
REM PDF Studio - Windows paketleme (Python 3.10+ kurulu olmali). Sonuc: dist\PDFStudio\PDFStudio.exe
REM Inno Setup 6 kuruluysa ayrica tek dosyalik kurulum da uretilir: dist\PDFStudio-Kurulum.exe
python -m venv .venv || goto :err
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -e ".[windows]" pyinstaller || goto :err
pyinstaller packaging\pdfstudio.spec --noconfirm || goto :err
set ISCC=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set ISCC="%ProgramFiles%\Inno Setup 6\ISCC.exe"
if defined ISCC (
  %ISCC% packaging\installer.iss || goto :err
  echo.
  echo Hazir: dist\PDFStudio-Kurulum.exe  ^(cift tikla, kur^)
) else (
  echo.
  echo Hazir: dist\PDFStudio\PDFStudio.exe
  echo Kurulum dosyasi icin Inno Setup 6 kurup bu dosyayi yeniden calistirin.
)
goto :eof
:err
echo HATA: yukaridaki mesaji kontrol edin.
exit /b 1
