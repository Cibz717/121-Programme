#!/bin/bash
# Double-click me on a Mac to launch Leadpack in your browser.
cd "$(dirname "$0")"
python3 -c "import yaml" 2>/dev/null || python3 -m pip install --user --quiet pyyaml
python3 app.py
