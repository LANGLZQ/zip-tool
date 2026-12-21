#!/usr/bin/env python3
"""打包成双击就能用的软件（PyInstaller）。

在本机运行：python3 build.py
- Windows 上产出 dist/zip-tool.exe
- macOS/Linux 上产出 dist/zip-tool
也可以用 GitHub Actions 在云端自动打 Windows 版，见 .github/workflows/build.yml
"""

import subprocess
import sys


def main() -> int:
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile", "--name", "zip-tool",
        "--collect-all", "py7zr",
        "--collect-all", "pyzipper",
        "zip_tool.py",
    ]
    print("运行：", " ".join(cmd))
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
