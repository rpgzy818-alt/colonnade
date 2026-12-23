#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查回廊官网静态站的本地链接与资源引用是否存在（不依赖第三方库）。

用法：python3 scripts/check-links.py [--root <站点目录>]
跳过：http(s)、mailto、tel、javascript、data、# 锚点，以及 __SIGNIN__ 等站外占位。
"""
from __future__ import annotations
import argparse, os, re, sys
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

SKIP_SCHEMES = ("http://", "https://", "//", "mailto:", "tel:", "javascript:", "data:", "#")

class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []
    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k in ("href", "src") and v:
                self.refs.append((tag, v))
            elif k == "srcset" and v:
                for part in v.split(","):
                    u = part.strip().split(" ")[0]
                    if u:
                        self.refs.append((tag, u))

def is_local(u: str) -> bool:
    s = u.strip()
    if not s or s.startswith(SKIP_SCHEMES):
        return False
    if s.startswith("__SITE__/"):
        return True
    if s.startswith("__"):
        return False
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", s):
        return False
    return True

def local_path(root: str, page: str, url: str):
    s = url.strip()
    if s.startswith("__SITE__/"):
        s = s[len("__SITE__"):]
    s = unquote(urlsplit(s).path)
    if not s:
        return None
    if s.startswith("/"):
        return os.path.normpath(os.path.join(root, s.lstrip("/")))
    return os.path.normpath(os.path.join(os.path.dirname(page), s))

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    pages, missing, ids = [], [], {}
    for dirpath, _, names in os.walk(root):
        if any(x in ("scripts", "dist", "__pycache__", ".git") for x in dirpath.split(os.sep)):
            continue
        for n in names:
            if n.endswith(".html"):
                pages.append(os.path.join(dirpath, n))
    for page in pages:
        html = open(page, encoding="utf-8").read()
        ids[page] = set(re.findall(r'id="([^"]+)"', html))
    total = 0
    for page in pages:
        p = LinkParser()
        p.feed(open(page, encoding="utf-8").read())
        for tag, u in p.refs:
            if not is_local(u):
                continue
            total += 1
            frag = urlsplit(u.strip()).fragment
            path = local_path(root, page, u)
            if path is None or not os.path.exists(path):
                missing.append("%s -> %s" % (os.path.relpath(page, root), u))
            elif frag and path.endswith(".html") and frag not in ids.get(path, set()):
                missing.append("%s -> %s (#%s 不存在)" % (os.path.relpath(page, root), u, frag))
    for m in missing:
        print("MISSING", m)
    if missing:
        print("本地链接检查失败：%d 个缺失" % len(missing))
        return 1
    print("本地链接检查通过：%d 个页面，%d 个引用，0 缺失" % (len(pages), total))
    return 0

if __name__ == "__main__":
    sys.exit(main())
