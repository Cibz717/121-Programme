@echo off
rem Double-click me on Windows to launch Leadpack in your browser.
cd /d "%~dp0"
python -c "import yaml" 2>NUL || python -m pip install --user --quiet pyyaml
python app.py
pause
