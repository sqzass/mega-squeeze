#!/bin/sh
# Linux / macOS equivalent of run.bat
cd "$(dirname "$0")"
exec python3 mega_manager.py "$@"
