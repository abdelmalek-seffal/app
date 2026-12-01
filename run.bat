@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==========================================
echo          FELLAHI - منصة فلاحي
echo     تثبيت المكتبات وتشغيل المنصة
echo ==========================================

set "PYTHON="
where py >nul 2>nul
if not errorlevel 1 set "PYTHON=py"
if not defined PYTHON (
    where python >nul 2>nul
    if not errorlevel 1 set "PYTHON=python"
)
if not defined PYTHON (
    echo [خطأ] لم يتم العثور على Python.
    echo ثبّت Python 3.10 أو أحدث مع تفعيل Add Python to PATH.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] إنشاء بيئة Python افتراضية...
    %PYTHON% -m venv .venv
    if errorlevel 1 goto :error
)

echo [2/3] تثبيت المكتبات المطلوبة (إن لم تكن مثبتة)...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :error

echo [3/3] تهيئة قاعدة البيانات وتشغيل المنصة...
".venv\Scripts\python.exe" app.py
goto :end

:error
echo.
echo [خطأ] تعذر إكمال التثبيت أو التشغيل. تحقق من اتصال الإنترنت وتثبيت Python.
pause
exit /b 1

:end
pause
endlocal
