#!/bin/bash
cd "$(dirname "$0")"
LOCAL_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || ifconfig | awk '/inet / && $2 != "127.0.0.1" {print $2; exit}')
HOST_NAME=$(hostname)
echo "=========================================================="
echo "🚀 Clio Files Studio rodando!"
echo "   • Este Mac:    http://localhost:8088"
echo "   • Rede local:  http://${LOCAL_IP}:8088"
echo "   • Por nome:    http://${HOST_NAME}:8088"
echo "=========================================================="
.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8088 --reload
