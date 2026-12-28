@echo off
"%~dp0sage.exe" --python %*
exit /b %errorlevel%
