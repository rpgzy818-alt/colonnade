#!/bin/sh
# 回廊 Colonnade 安装脚本（macOS / Linux）
# 只做三件事：查 Python、把 colon 命令挂到 PATH、跑一次体检。不动系统配置。
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "== 回廊 Colonnade 安装 =="
if ! command -v python3 >/dev/null 2>&1; then
  echo "✗ 没找到 python3。请先安装 Python 3.8+：https://www.python.org/downloads/ 或 brew install python"
  exit 1
fi
python3 - <<'PY' || { echo "✗ Python 版本低于 3.8，请升级后重试"; exit 1; }
import sys
raise SystemExit(0 if sys.version_info >= (3, 8) else 1)
PY
echo "✓ Python $(python3 -V 2>&1 | awk '{print $2}')"

chmod +x "$DIR/bin/colon" 2>/dev/null || true

BIN="$HOME/.local/bin"
mkdir -p "$BIN"
ln -sf "$DIR/bin/colon" "$BIN/colon"
echo "✓ 已链接命令：$BIN/colon → $DIR/bin/colon"

case ":$PATH:" in
  *":$BIN:"*) echo "✓ $BIN 已在 PATH 中" ;;
  *)
    echo "！$BIN 还不在 PATH。把下面这行加到你的 ~/.zshrc 或 ~/.bashrc 后重开终端："
    echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
    ;;
esac

echo
echo "== 体检 =="
PYTHONPATH="$DIR${PYTHONPATH:+:$PYTHONPATH}" python3 -m colonnade.cli doctor || true

cat <<EOF

下一步：
  cd "$DIR"
  ./bin/colon init --project <房间key> --name "<房间名>" --agent <本机agent名>
  打开 http://127.0.0.1:8787

把下面这句发给你的其他 Agent 即可拉它上台（完整模板见 docs/agent-prompts.md）：
  「读 $DIR/AGENTS.md 并照做。你是 @<名字>，先运行 $DIR/bin/colon poll。」
EOF