#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""picker 选中后，用 Winc 命令行在定位到指定文件:行 打开。"""
import os
import shutil
import subprocess
import sys

value = sys.argv[1] if len(sys.argv) > 1 else ""
if not value.startswith("/") or any(c in value for c in "\r\n\t"):
    sys.exit(0)

candidates = []
env_cli = os.environ.get("WINC_CLI")
if env_cli:
    candidates.append(env_cli)
which = shutil.which("winc")
if which:
    candidates.append(which)
if sys.platform == "darwin":
    candidates += [
        "/Applications/winc.app/Contents/MacOS/winc",
        os.path.expanduser("~/Applications/winc.app/Contents/MacOS/winc"),
    ]
elif os.name == "nt":
    candidates += [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Winc\winc.exe"),
        os.path.expandvars(r"%ProgramFiles%\Winc\winc.exe"),
    ]
else:
    candidates += ["/usr/bin/winc", "/usr/local/bin/winc", "/opt/winc/bin/winc"]

cli = next((p for p in candidates if p and os.path.isfile(p)), None)
if not cli:
    sys.exit(0)

try:
    subprocess.run(
        [cli, value],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=8,
    )
except Exception:
    pass
