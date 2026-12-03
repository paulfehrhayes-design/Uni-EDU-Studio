#!/bin/bash
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "Installing dependencies..."
pip3 install -r backend/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

echo "Building the hosted frontend from current source..."
bash backend/build_frontend.sh

echo "Starting Server..."
export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}$PROJECT_DIR/unitree_sdk2_python"
python3 backend/server.py