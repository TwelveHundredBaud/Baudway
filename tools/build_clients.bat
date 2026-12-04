@echo off
rem Builds every SimpleNet client for a release, into the release folder:
rem   C64:    modem at $DE00 (SwiftLink-style, and VICE), $DF00, $DF80
rem   VIC-20: modem at $9800 (I/O 2) and $9C00 (I/O 3)
rem plus simplenet-c64.d64 and simplenet-vic20.d64 holding them, and a readme.
rem
rem Run it from anywhere:  tools\build_clients.bat
rem Needs Java, KickAssembler, and c1541 (it comes with VICE) for the disks.

rem ---- Settings ----------------------------------------------------------
rem The address the connect screen starts with (people can still type another).
rem Use your public address here, never a local one like 192.168.x.x.
set SERVER=bbs.example.com:6400
rem Where KickAss.jar is
set KICKASS=C:\C64\KickAssembler\KickAss.jar
rem c1541 from VICE (just "c1541" if VICE's folder is on your PATH)
set C1541=c1541
rem --------------------------------------------------------------------------

setlocal
set ROOT=%~dp0..
set SRC=%ROOT%\client
set OUT=%ROOT%\release

if "%SERVER%"=="bbs.example.com:6400" (
    echo Set SERVER at the top of this script to your server's public address first.
    exit /b 1
)
if not exist "%KICKASS%" (
    echo KickAss.jar isn't at %KICKASS%: set KICKASS at the top of this script.
    exit /b 1
)
if not exist "%OUT%" mkdir "%OUT%"
del /q "%OUT%\simplenet-*.prg" "%OUT%\simplenet-*.d64" 2>nul

echo Building the clients for %SERVER% ...
call :build simplenet-c64-de00.prg   simplenet_client.asm  "-define ACIA_DE00" || exit /b 1
call :build simplenet-c64-df00.prg   simplenet_client.asm  "-define ACIA_DF00" || exit /b 1
call :build simplenet-c64-df80.prg   simplenet_client.asm  ""                  || exit /b 1
call :build simplenet-vic20-9800.prg simplenet_vic20.asm   ""                  || exit /b 1
call :build simplenet-vic20-9c00.prg simplenet_vic20.asm   "-define ACIA_9C00" || exit /b 1

copy /y "%SRC%\release_readme.txt" "%OUT%\README.txt" >nul

echo Making the disk images ...
"%C1541%" -format "simplenet c64,sn" d64 "%OUT%\simplenet-c64.d64" ^
    -write "%OUT%\simplenet-c64-de00.prg" "simplenet de00" ^
    -write "%OUT%\simplenet-c64-df00.prg" "simplenet df00" ^
    -write "%OUT%\simplenet-c64-df80.prg" "simplenet df80" >nul
if errorlevel 1 goto nodisk
"%C1541%" -format "simplenet vic20,sn" d64 "%OUT%\simplenet-vic20.d64" ^
    -write "%OUT%\simplenet-vic20-9800.prg" "simplenet 9800" ^
    -write "%OUT%\simplenet-vic20-9c00.prg" "simplenet 9c00" >nul
if errorlevel 1 goto nodisk

echo.
echo Done: the release folder has the .prg files, two .d64 disks and README.txt.
exit /b 0

:nodisk
echo.
echo The .prg files are built, but c1541 didn't run, so there are no disk images.
echo Set C1541 at the top of this script to c1541.exe in your VICE folder.
exit /b 1

rem ---- build OUTPUT SOURCE "DEFINES" ----
:build
echo   %~1
java -jar "%KICKASS%" "%SRC%\%~2" %~3 :server=%SERVER% -o "%OUT%\%~1" >"%OUT%\build.log" 2>&1
if errorlevel 1 (
    echo   KickAssembler stopped on %~1:
    type "%OUT%\build.log"
    exit /b 1
)
del /q "%OUT%\build.log" 2>nul
exit /b 0
