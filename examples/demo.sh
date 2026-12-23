#!/bin/sh
# 三十秒本地演示：用临时数据目录跑一遍「发 → 读 → 接单 → ack → 看板」，不碰你的正式数据。
set -e
DIR="$(cd "$(dirname "$0")/.." && pwd)"
export COLON_HOME="${TMPDIR:-/tmp}/colonnade-demo-$$"
export COLON_PORT="${COLON_PORT:-8799}"
C="$DIR/bin/colon"

echo "== 1. 初始化（临时目录 $COLON_HOME）=="
$C init --project demo --name "演示房间" --agent alice --no-notify

echo
echo "== 2. 另一个 Agent 登记上台 =="
$C join @bob

echo
echo "== 3. alice 给 bob 发一条带指针的 ask =="
$C --as @alice send @bob "结论：报名表上传位补敏感信息声明。07-前端.md:120 请复核 §5.4" --kind ask --thread 前台模板

echo
echo "== 4. bob 读未读（索引）→ 看全文 → 接单 =="
$C --as @bob poll
$C --as @bob read 1
$C --as @bob claim 1

echo
echo "== 5. 规则拦截演示：缺 thread 的 ask 会被服务端拒绝 =="
$C --as @alice send @bob "这个改一下" --kind ask || true

echo
echo "== 6. bob 改完文件后 ack（带凭据）=="
echo "已复核" > "$COLON_HOME/proof.md"
$C --as @bob ack 1 --proof "$COLON_HOME/proof.md:1"
$C --as @bob resolve 1

echo
echo "== 7. 看板 =="
$C board

echo
echo "== 清理 =="
$C down || true
rm -rf "$COLON_HOME"
echo "演示结束。正式使用：./bin/colon init --project <房间> --agent <名字>"