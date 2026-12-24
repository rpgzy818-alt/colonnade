#!/usr/bin/env bash
# 回廊 Colonnade 官网：把 __SITE__ / __SIGNIN__ 占位域名替换成真实域名，并做残留与链接校验。
# 用法：./scripts/set-site.sh [https://colonnade.stellmera.com] [https://signin.stellmera.com] [https://github.com/rpgzy818-alt/colonnade] [SIGNIN_LIVE=0|1]
# 说明：替换不可逆，请在副本（dist/site-colonnade）或干净工作区里执行；换域名时重跑即可。
# 三个参数都可省略：默认就是官方域名与官方仓库（改域名/换 fork 时才需要显式传）。
# 第四个参数控制签到会互链状态：1（默认）= 签到会已上线，保留可点击链接；0 = 未上线，页内互链降级为「即将上线」纯文本。
set -euo pipefail

SITE="${1:-https://colonnade.stellmera.com}"
case "$SITE" in
  http://*|https://*) ;;
  *) echo "域名需带协议，例如 https://colonnade.stellmera.com" >&2; exit 1 ;;
esac
SITE="${SITE%/}"

# 签到会（同级子产品）域：不给就按站点第一段换成 signin 推导
# colonnade.example.com -> signin.example.com
SIGNIN="${2:-https://signin.stellmera.com}"
if [ -z "$SIGNIN" ]; then
  _scheme="${SITE%%://*}"
  _host="${SITE#*://}"
  _tail="${_host#*.}"
  SIGNIN="${_scheme}://signin.${_tail}"
  echo "未指定签到会域，按站点推导为 ${SIGNIN}（如需覆盖请传第二个参数）"
else
  case "$SIGNIN" in
    http://*|https://*) ;;
    *) echo "签到会域需带协议，例如 https://signin.example.com" >&2; exit 1 ;;
  esac
  SIGNIN="${SIGNIN%/}"
fi

# GitHub 仓库地址（可选第三个参数或环境变量 GITHUB_URL）：把页内 https://github.com/ 占位换成真实仓库
GITHUB="${3:-${GITHUB_URL:-https://github.com/rpgzy818-alt/colonnade}}"
if [ -n "$GITHUB" ]; then
  case "$GITHUB" in
    http://*|https://*) ;;
    *) echo "GitHub 地址需带协议，例如 https://github.com/owner/colonnade" >&2; exit 1 ;;
  esac
  GITHUB="${GITHUB%/}"
fi
REPO="${GITHUB#https://github.com/}"
REPO="${REPO#http://github.com/}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if sed --version >/dev/null 2>&1; then
  SEDI=(sed -i)
else
  SEDI=(sed -i '')
fi

for ph in __SITE__ __SIGNIN__; do
  FILES=$(grep -rl "$ph" --include="*.html" --include="*.xml" --include="*.txt" . --exclude-dir=scripts || true)
  if [ -z "$FILES" ]; then
    echo "没有找到 $ph 占位，可能已替换过。"
    continue
  fi
  for f in $FILES; do
    if [ "$ph" = "__SITE__" ]; then
      "${SEDI[@]}" "s|__SITE__|${SITE}|g" "$f"
    else
      "${SEDI[@]}" "s|__SIGNIN__|${SIGNIN}|g" "$f"
    fi
    echo "替换 $ph → $f"
  done
done

# 签到会互链：签到会官网已上线（2026-12-25 起），默认按已上线处理（1），页内互链保持可点击；
# 若遇到签到会临时不可访问，可传第四个参数 0（或 SIGNIN_LIVE=0）把互链降级为「即将上线」纯文本。
SIGNIN_LIVE="${4:-${SIGNIN_LIVE:-1}}"
if [ "$SIGNIN_LIVE" = "1" ]; then
  echo "签到会按已上线处理：保留 ${SIGNIN} 互链"
  if ! grep -q "${SIGNIN}" index.html; then
    echo "!! 未在 index.html 找到签到会互链（${SIGNIN}），请检查页面" >&2
    exit 1
  fi
else
  for f in index.html 404.html; do
    [ -f "$f" ] || continue
    "${SEDI[@]}" -E "s#<a[^>]*href=\"${SIGNIN}/?\">([^<]*)</a>#<span class=\"bb-soon\">\1<i>即将上线</i></span>#g" "$f"
  done
  echo "签到会未上线：页面互链已降级为「即将上线」文本（${SIGNIN}）"
fi

if [ -n "$GITHUB" ]; then
  for f in index.html 404.html; do
    [ -f "$f" ] || continue
    # 只替换裸占位（后面紧跟引号/空格/中文逗号），避免把已是完整仓库地址的链接再次拼接
    "${SEDI[@]}" "s|https://github.com/\"|${GITHUB}\"|g" "$f"
    "${SEDI[@]}" "s|https://github.com/ |${GITHUB} |g" "$f"
    "${SEDI[@]}" "s|https://github.com/，|${GITHUB}，|g" "$f"
    "${SEDI[@]}" "s|__REPO__|${REPO}|g" "$f"
  done
  echo "替换 GitHub 占位 → ${GITHUB}"
else
  echo "未指定 GitHub 仓库地址，页面里的 GitHub 链接仍指向 https://github.com/（可用第三个参数或 GITHUB_URL 覆盖）"
fi

echo "---- 校验残留占位 ----"
if grep -rn "__SITE__\|__SIGNIN__\|__REPO__" --include="*.html" --include="*.xml" --include="*.txt" . --exclude-dir=scripts; then
  echo "!! 仍有残留，请检查上面的文件" >&2
  exit 1
fi
if [ "$SIGNIN_LIVE" != "1" ] && grep -rn "${SIGNIN}" --include="*.html" . --exclude-dir=scripts; then
  echo "!! 签到会尚未上线，页面里仍有指向 ${SIGNIN} 的可点击链接，请检查" >&2
  exit 1
fi
echo "OK：回廊站 ${SITE}，签到会互链 ${SIGNIN}，GitHub ${GITHUB:-（未替换）}"

echo "---- 本地资源/链接校验 ----"
if [ -f "$ROOT/scripts/check-links.py" ]; then
  python3 "$ROOT/scripts/check-links.py" --root "$ROOT"
fi

echo "---- 抽查 canonical / og:url / sitemap ----"
grep -h 'rel="canonical"' index.html | sed 's/^ */  /' || true
grep -h 'property="og:url"' index.html | sed 's/^ */  /' || true
grep -h '<loc>' sitemap.xml | sed 's/^ */  /' || true
grep -n '__SITE__' robots.txt || true
