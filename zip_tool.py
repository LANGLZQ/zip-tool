#!/usr/bin/env python3
"""小狗压缩工具：压缩、解压、查看压缩包。

支持格式：.zip、.tar、.tar.gz、.tgz
只用 Python 标准库，不需要安装任何包。

用法：
    python3 zip_tool.py compress 输出.zip 文件1 文件夹1
    python3 zip_tool.py compress 输出.tar.gz 文件1 文件夹1
    python3 zip_tool.py extract 压缩包.zip 输出目录
    python3 zip_tool.py list 压缩包.zip
    python3 zip_tool.py gui
"""

from __future__ import annotations

import argparse
import sys
import tarfile
import zipfile
from pathlib import Path


def _is_zip(path: Path) -> bool:
    return path.suffix.lower() == ".zip"


def _is_tar(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz"))


def compress(output: Path, inputs: list[Path]) -> Path:
    """把文件/文件夹压缩到 output，自动按后缀选格式。"""
    if not inputs:
        raise ValueError("至少要给一个要压缩的文件或文件夹")
    for item in inputs:
        if not item.exists():
            raise FileNotFoundError(f"找不到：{item}")
    output.parent.mkdir(parents=True, exist_ok=True)

    if _is_zip(output):
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for item in inputs:
                if item.is_dir():
                    for file in sorted(item.rglob("*")):
                        if file.is_file():
                            zf.write(file, arcname=Path(item.name) / file.relative_to(item))
                else:
                    zf.write(item, arcname=item.name)
    elif _is_tar(output):
        mode = "w:gz" if output.name.lower().endswith((".tar.gz", ".tgz")) else "w"
        if output.name.lower().endswith(".tar.bz2"):
            mode = "w:bz2"
        elif output.name.lower().endswith(".tar.xz"):
            mode = "w:xz"
        with tarfile.open(output, mode) as tf:
            for item in inputs:
                tf.add(item, arcname=item.name)
    else:
        raise ValueError("输出文件后缀必须是 .zip、.tar、.tar.gz 或 .tgz")
    return output


def _safe_target(base: Path, member_name: str) -> Path:
    """防止压缩包里的 ../ 路径写到输出目录外面。"""
    target = (base / member_name).resolve()
    base_resolved = base.resolve()
    if target != base_resolved and base_resolved not in target.parents:
        raise ValueError(f"不安全的路径，已拒绝解压：{member_name}")
    return target


def extract(archive: Path, output_dir: Path) -> Path:
    """解压到 output_dir，带路径穿越防护。"""
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    output_dir.mkdir(parents=True, exist_ok=True)

    if _is_zip(archive):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                _safe_target(output_dir, info.filename)
            zf.extractall(output_dir)
    elif _is_tar(archive):
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                _safe_target(output_dir, member.name)
                if member.issym() or member.islnk():
                    raise ValueError(f"不安全的链接，已拒绝解压：{member.name}")
            tf.extractall(output_dir, filter="data")
    else:
        raise ValueError("只支持 .zip、.tar、.tar.gz、.tgz")
    return output_dir


def list_contents(archive: Path) -> list[str]:
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if _is_zip(archive):
        with zipfile.ZipFile(archive) as zf:
            return zf.namelist()
    if _is_tar(archive):
        with tarfile.open(archive) as tf:
            return tf.getnames()
    raise ValueError("只支持 .zip、.tar、.tar.gz、.tgz")


def run_gui() -> int:
    """简单图形界面（需要系统带 tkinter）。"""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except ImportError:
        print("这台机器没有 tkinter，请用命令行模式。", file=sys.stderr)
        return 1

    root = tk.Tk()
    root.title("小狗压缩工具")
    root.geometry("420x220")

    def do_compress() -> None:
        files = filedialog.askopenfilenames(title="选择要压缩的文件")
        if not files:
            return
        output = filedialog.asksaveasfilename(
            title="保存压缩包", defaultextension=".zip",
            filetypes=[("ZIP", "*.zip"), ("TAR.GZ", "*.tar.gz")],
        )
        if not output:
            return
        try:
            compress(Path(output), [Path(f) for f in files])
            messagebox.showinfo("完成", f"已压缩到：{output}")
        except Exception as exc:  # noqa: BLE001 - GUI 里直接提示用户
            messagebox.showerror("失败", str(exc))

    def do_extract() -> None:
        archive = filedialog.askopenfilename(
            title="选择压缩包",
            filetypes=[("压缩包", "*.zip *.tar *.tar.gz *.tgz"), ("所有文件", "*.*")],
        )
        if not archive:
            return
        output_dir = filedialog.askdirectory(title="选择解压目录")
        if not output_dir:
            return
        try:
            extract(Path(archive), Path(output_dir))
            messagebox.showinfo("完成", f"已解压到：{output_dir}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))

    tk.Label(root, text="小狗压缩工具 🐶", font=("", 16, "bold")).pack(pady=18)
    tk.Button(root, text="压缩文件", width=24, command=do_compress).pack(pady=6)
    tk.Button(root, text="解压文件", width=24, command=do_extract).pack(pady=6)
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="小狗压缩工具：压缩 / 解压 / 查看")
    sub = parser.add_subparsers(dest="command", required=True)

    p_compress = sub.add_parser("compress", help="压缩文件或文件夹")
    p_compress.add_argument("output", type=Path, help="输出压缩包，如 out.zip / out.tar.gz")
    p_compress.add_argument("inputs", nargs="+", type=Path, help="要压缩的文件或文件夹")

    p_extract = sub.add_parser("extract", help="解压")
    p_extract.add_argument("archive", type=Path)
    p_extract.add_argument("output_dir", type=Path)

    p_list = sub.add_parser("list", help="查看压缩包内容")
    p_list.add_argument("archive", type=Path)

    sub.add_parser("gui", help="打开图形界面")

    args = parser.parse_args(argv)
    try:
        if args.command == "compress":
            result = compress(args.output, args.inputs)
            print(f"压缩完成：{result}（{result.stat().st_size} 字节）")
        elif args.command == "extract":
            result = extract(args.archive, args.output_dir)
            print(f"解压完成：{result}")
        elif args.command == "list":
            for name in list_contents(args.archive):
                print(name)
        elif args.command == "gui":
            return run_gui()
    except (FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
