#!/usr/bin/env bash
# agentdiff 桌面版构建链(Tauri 2 + PyInstaller sidecar)。
# 产物: src-tauri/target/release/bundle/nsis/agentdiff_0.1.0_x64-setup.exe
# 前置(一次性): rustup + VS Build Tools(VCTools) + pip install pyinstaller
set -euo pipefail
cd "$(dirname "$0")"

TRIPLE=x86_64-pc-windows-msvc
export CARGO_HOME="${CARGO_HOME:-/d/cargo}"
export RUSTUP_HOME="${RUSTUP_HOME:-/d/rustup}"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-/d/cargo-target}"
export PATH="$CARGO_HOME/bin:$PATH"

echo "── ① 前端静态导出(Next.js → web/out) ──"
(cd web && npm run build)

echo "── ② sidecar 打包(FastAPI → onefile exe) ──"
python -m PyInstaller --noconfirm --onefile --name agentdiff-server \
  --distpath dist-onefile \
  --add-data "web/out;web/out" --add-data "app;app" --add-data "skills;skills" --add-data "config.yaml;." \
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto \
  --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.protocols.websockets.auto \
  --hidden-import uvicorn.lifespan.on --hidden-import sse_starlette \
  --collect-submodules app \
  desktop_server.py
mkdir -p src-tauri/binaries
cp "dist-onefile/agentdiff-server.exe" "src-tauri/binaries/agentdiff-server-${TRIPLE}.exe"

echo "── ③ Tauri 打包(Rust 壳 + NSIS 安装包) ──"
(cd src-tauri && npx tauri build)

echo "── 完成 ──"
ls -la src-tauri/target/release/bundle/nsis/ 2>/dev/null || ls -la "$CARGO_TARGET_DIR/release/bundle/nsis/"
