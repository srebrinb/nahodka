@echo off
cd /d "%~dp0"
if not exist data\catalog.db python indexer.py
start "" http://127.0.0.1:8765
python app.py
