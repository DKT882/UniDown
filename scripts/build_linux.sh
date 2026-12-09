#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -x ".venv/bin/pyinstaller" ]; then
  echo "PyInstaller not found in .venv. Run scripts/setup_dev.sh first." >&2
  exit 1
fi

.venv/bin/pyinstaller --noconfirm --clean scripts/universal_downloader.spec
echo "Build complete: $ROOT_DIR/dist/UniversalDownloader/UniversalDownloader"

