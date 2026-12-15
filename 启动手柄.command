#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
if ! command -v pm2 >/dev/null; then
  echo "没有找到 PM2，改用前台运行。按 Control+C 停止。"
  python="${CC_PYTHON:-python3}"
  if [[ -z "${CC_PYTHON:-}" ]]; then
    if [[ -x .venv/bin/python ]]; then python=".venv/bin/python"
    elif [[ -x "$HOME/miniconda3/bin/python" ]]; then python="$HOME/miniconda3/bin/python"
    fi
  fi
  exec "$python" main.py
fi
pm2 start ecosystem.config.js --only xbox
