#!/bin/sh
cd "$(dirname "$0")"
exec python3 mega_manager.py "$@"
