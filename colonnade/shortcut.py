"""回廊桌面快捷方式：在桌面放一个带图标的「回廊」，双击用默认浏览器打开回廊。

- macOS：生成 `~/Desktop/回廊.app`（本地启动器小包，内含回廊图标；双击即 open 网页）
  系统没有 iconutil/sips 时降级成 `回廊.webloc`
- Windows：生成 `~/Desktop/回廊.url`
- Linux：生成 `~/Desktop/回廊.desktop`

每次生成都覆盖旧的（URL 跟着当前端口/房间更新），不碰桌面上的其它文件。
"""

import os
import platform
import subprocess
import tempfile
from pathlib import Path

from . import __version__

NAME = "回廊"
ICON_PNG = Path(__file__).resolve().parent / "icon.png"

PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>{name}</string>
  <key>CFBundleDisplayName</key><string>{name}</string>
  <key>CFBundleIdentifier</key><string>com.stellmera.colonnade.desktop</string>
  <key>CFBundleVersion</key><string>{ver}</string>
  <key>CFBundleShortVersionString</key><string>{ver}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>colonnade</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
"""

WEBLOC = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>URL</key><string>{url}</string>
</dict></plist>
"""


def _desktop():
    d = Path.home() / "Desktop"
    if not d.is_dir():
        raise RuntimeError("找不到桌面目录：%s" % d)
    return d


def shortcut_path():
    d = Path.home() / "Desktop"
    sysname = platform.system()
    if sysname == "Darwin":
        return d / (NAME + ".app")
    if sysname == "Windows":
        return d / (NAME + ".url")
    return d / (NAME + ".desktop")


def shortcut_exists():
    p = shortcut_path()
    if p.exists():
        return True
    if platform.system() == "Darwin":
        return (p.parent / (NAME + ".webloc")).exists()
    return False


def _make_icns(png, out):
    """用系统自带 sips + iconutil 把 1024 PNG 打成 .icns；失败返回 False。"""
    sips, iconutil = "/usr/bin/sips", "/usr/bin/iconutil"
    if not (os.path.exists(sips) and os.path.exists(iconutil)):
        return False
    sizes = [(16, "icon_16x16.png"), (32, "icon_16x16@2x.png"), (32, "icon_32x32.png"),
             (64, "icon_32x32@2x.png"), (128, "icon_128x128.png"), (256, "icon_128x128@2x.png"),
             (256, "icon_256x256.png"), (512, "icon_256x256@2x.png"),
             (512, "icon_512x512.png"), (1024, "icon_512x512@2x.png")]
    try:
        with tempfile.TemporaryDirectory() as td:
            iconset = Path(td) / "icon.iconset"
            iconset.mkdir()
            for px, nm in sizes:
                subprocess.run([sips, "-z", str(px), str(px), str(png), "--out", str(iconset / nm)],
                               capture_output=True, check=True, timeout=20)
            subprocess.run([iconutil, "-c", "icns", str(iconset), "-o", str(out)],
                           capture_output=True, check=True, timeout=20)
        return out.exists() and out.stat().st_size > 0
    except Exception:
        return False


def _install_macos(url, desktop):
    app = desktop / (NAME + ".app")
    contents = app / "Contents"
    macos, res = contents / "MacOS", contents / "Resources"
    macos.mkdir(parents=True, exist_ok=True)
    res.mkdir(parents=True, exist_ok=True)
    (contents / "PkgInfo").write_text("APPL????", encoding="utf-8")
    (contents / "Info.plist").write_text(PLIST.format(name=NAME, ver=__version__), encoding="utf-8")
    exe = macos / "colonnade"
    exe.write_text('#!/bin/sh\nexec /usr/bin/open "%s"\n' % url, encoding="utf-8")
    os.chmod(exe, 0o755)
    icon = res / "icon.icns"
    if not (ICON_PNG.exists() and _make_icns(ICON_PNG, icon)):
        try:
            icon.unlink()
        except OSError:
            pass
        # 降级：.webloc（没图标，但能点开）
        webloc = desktop / (NAME + ".webloc")
        webloc.write_text(WEBLOC.format(url=url), encoding="utf-8")
    # 让 Finder 立刻刷新图标
    try:
        subprocess.run(["/usr/bin/touch", str(app)], capture_output=True, timeout=5)
    except Exception:
        pass
    return app


def _install_windows(url, desktop):
    p = desktop / (NAME + ".url")
    p.write_text("[InternetShortcut]\r\nURL=%s\r\n" % url, encoding="utf-8")
    return p


def _install_linux(url, desktop):
    p = desktop / (NAME + ".desktop")
    p.write_text("[Desktop Entry]\nType=Link\nName=%s\nURL=%s\nIcon=%s\n" % (NAME, url, ICON_PNG),
                 encoding="utf-8")
    try:
        os.chmod(p, 0o755)
    except OSError:
        pass
    return p


def install(url):
    """在桌面生成/更新「回廊」快捷方式，返回 {ok, path, url, platform}。"""
    desktop = _desktop()
    sysname = platform.system()
    if sysname == "Darwin":
        p = _install_macos(url, desktop)
    elif sysname == "Windows":
        p = _install_windows(url, desktop)
    else:
        p = _install_linux(url, desktop)
    return {"ok": True, "path": str(p), "url": url, "platform": sysname}
