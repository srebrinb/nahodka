#!/bin/sh
# Без аргументи: пуска уеб приложението (и прави индекса, ако го няма).
# С аргументи изпълнява тях, напр.:  podman compose run --rm bgtorrent python indexer.py
set -e
if [ "$#" -gt 0 ]; then
    exec "$@"
fi
mkdir -p "$BGT_DATA_DIR"
if [ ! -f "$BGT_DATA_DIR/catalog.db" ]; then
    echo "Няма $BGT_DATA_DIR/catalog.db -> индексиране (около час; по-бързо е да го копираш от Windows)"
    python indexer.py
fi
exec python -u app.py
