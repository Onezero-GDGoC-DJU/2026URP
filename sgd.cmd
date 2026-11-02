@echo off
rem student-github-dashboard 개발 도구 (Windows: PowerShell, cmd, 탐색기에서 더블클릭)
rem 사용법: sgd          -> 메뉴
rem        sgd help     -> 명령 목록
setlocal
chcp 65001 >nul
cd /d "%~dp0"

docker info >nul 2>&1
if errorlevel 1 (
  echo Docker가 실행 중이 아닙니다. Docker Desktop을 켠 뒤 다시 실행하세요.
  if "%~1"=="" pause
  exit /b 1
)

set "SGD_AWS_DIR=%USERPROFILE%\.aws"
set "SGD_HOST_OS=Windows"
if not exist "%SGD_AWS_DIR%" mkdir "%SGD_AWS_DIR%"

docker compose --progress quiet -f tools\toolbox\compose.yml run --rm --build toolbox %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
