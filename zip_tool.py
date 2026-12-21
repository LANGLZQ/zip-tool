#!/usr/bin/env python3
"""小狗压缩工具：压缩、解压、查看压缩包。

支持格式：.zip、.tar、.tar.gz、.tgz
只用 Python 标准库，不需要安装任何包。

用法：
    python3 zip_tool.py compress 输出.zip 文件1 文件夹1
    python3 zip_tool.py extract 压缩包.zip 输出目录
    python3 zip_tool.py smart 压缩包.zip 输出目录   # 智能解压
    python3 zip_tool.py list 压缩包.zip
    python3 zip_tool.py info 压缩包.zip            # 大小/压缩率/安全报告
    python3 zip_tool.py test 压缩包.zip            # 完整性测试
    python3 zip_tool.py hash 文件                  # SHA-256
    python3 zip_tool.py split 大文件.zip 10         # 按 10MB 分卷
    python3 zip_tool.py join 大文件.zip.001 输出.zip
    python3 zip_tool.py gui
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

VERSION = "3.0.0"
# 解压安全上限：防压缩炸弹把磁盘写满
MAX_EXTRACT_BYTES = 20 * 1024**3
MAX_EXTRACT_FILES = 100_000
MAX_RATIO = 1000  # 解压后/压缩前 超过这个倍数视为可疑


def _is_zip(path: Path) -> bool:
    return path.suffix.lower() == ".zip"


def _is_7z(path: Path) -> bool:
    return path.suffix.lower() == ".7z"


def _require(module: str, package: str):
    try:
        return __import__(module)
    except ImportError as exc:
        raise ValueError(
            f"这个功能需要安装 {package}：pip install {package}"
        ) from exc


def _is_tar(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz"))


def compress(output: Path, inputs: list[Path], level: int = 9, password: str | None = None) -> Path:
    """把文件/文件夹压缩到 output，自动按后缀选格式。"""
    if not inputs:
        raise ValueError("至少要给一个要压缩的文件或文件夹")
    for item in inputs:
        if not item.exists():
            raise FileNotFoundError(f"找不到：{item}")
    output.parent.mkdir(parents=True, exist_ok=True)

    if _is_7z(output):
        py7zr = _require("py7zr", "py7zr")
        with py7zr.SevenZipFile(output, "w", password=password) as archive:
            for item in inputs:
                archive.writeall(item, arcname=item.name)
    elif _is_zip(output) and password:
        pyzipper = _require("pyzipper", "pyzipper")
        with pyzipper.AESZipFile(
            output, "w", compression=pyzipper.ZIP_DEFLATED,
            encryption=pyzipper.WZ_AES,
        ) as zf:
            zf.setpassword(password.encode())
            for item in inputs:
                if item.is_dir():
                    for file in sorted(item.rglob("*")):
                        if file.is_file():
                            zf.write(file, arcname=Path(item.name) / file.relative_to(item))
                else:
                    zf.write(item, arcname=item.name)
    elif _is_zip(output):
        level = max(0, min(9, level))
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=level) as zf:
            for item in inputs:
                if item.is_dir():
                    for file in sorted(item.rglob("*")):
                        if file.is_file():
                            zf.write(file, arcname=Path(item.name) / file.relative_to(item))
                else:
                    zf.write(item, arcname=item.name)
    elif _is_tar(output):
        if password:
            raise ValueError("tar 格式不支持密码加密，请用 .zip 或 .7z")
        mode = "w:gz" if output.name.lower().endswith((".tar.gz", ".tgz")) else "w"
        if output.name.lower().endswith(".tar.bz2"):
            mode = "w:bz2"
        elif output.name.lower().endswith(".tar.xz"):
            mode = "w:xz"
        with tarfile.open(output, mode) as tf:
            for item in inputs:
                tf.add(item, arcname=item.name)
    else:
        raise ValueError("输出文件后缀必须是 .zip、.7z、.tar、.tar.gz 或 .tgz")
    return output


def _safe_target(base: Path, member_name: str) -> Path:
    """防止压缩包里的 ../ 路径写到输出目录外面。"""
    target = (base / member_name).resolve()
    base_resolved = base.resolve()
    if target != base_resolved and base_resolved not in target.parents:
        raise ValueError(f"不安全的路径，已拒绝解压：{member_name}")
    return target


def extract(archive: Path, output_dir: Path, password: str | None = None) -> Path:
    """解压到 output_dir，带路径穿越防护。"""
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    problems = [p for p in safety_report(archive) if "重复" not in p]
    if problems:
        raise ValueError("安全检查未通过：" + "；".join(problems))
    output_dir.mkdir(parents=True, exist_ok=True)

    if _is_7z(archive):
        py7zr = _require("py7zr", "py7zr")
        with py7zr.SevenZipFile(archive, "r", password=password) as zf:
            for name in zf.getnames():
                _safe_target(output_dir, name)
            zf.extractall(path=output_dir)
    elif _is_zip(archive):
        # AES 加密的 zip 需要 pyzipper；普通 zip 用标准库
        try:
            import pyzipper
            opener = pyzipper.AESZipFile
        except ImportError:
            opener = zipfile.ZipFile
        with opener(archive) as zf:
            for info in zf.infolist():
                _safe_target(output_dir, info.filename)
            zf.extractall(output_dir, pwd=password.encode() if password else None)
    elif _is_tar(archive):
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                _safe_target(output_dir, member.name)
                if member.issym() or member.islnk():
                    raise ValueError(f"不安全的链接，已拒绝解压：{member.name}")
            tf.extractall(output_dir, filter="data")
    else:
        raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz")
    return output_dir


def list_contents(archive: Path) -> list[str]:
    return [e.name for e in inspect_archive(archive)]


@dataclass
class ArchiveEntry:
    name: str
    size: int          # 解压后大小
    compressed: int    # 压缩后大小（tar 无单文件压缩大小时等于 size）
    is_dir: bool = False


def inspect_archive(archive: Path) -> list[ArchiveEntry]:
    """不解压，先看包里有什么、多大。"""
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if _is_zip(archive):
        with zipfile.ZipFile(archive) as zf:
            return [
                ArchiveEntry(i.filename, i.file_size, i.compress_size, i.is_dir())
                for i in zf.infolist()
            ]
    if _is_7z(archive):
        py7zr = _require("py7zr", "py7zr")
        with py7zr.SevenZipFile(archive, "r") as zf:
            return [
                ArchiveEntry(
                    i.filename,
                    i.uncompressed or 0,
                    i.compressed or 0,
                    bool(i.is_directory),
                )
                for i in zf.list()
            ]
    if _is_tar(archive):
        with tarfile.open(archive) as tf:
            return [
                ArchiveEntry(m.name, m.size, m.size, m.isdir())
                for m in tf.getmembers()
            ]
    raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz")


def safety_report(archive: Path) -> list[str]:
    """解压前安全检查，返回问题列表；空列表表示没发现问题。"""
    problems: list[str] = []
    entries = inspect_archive(archive)
    total = sum(e.size for e in entries)
    packed = max(1, archive.stat().st_size)
    if len(entries) > MAX_EXTRACT_FILES:
        problems.append(f"文件数量过多：{len(entries)} 个")
    if total > MAX_EXTRACT_BYTES:
        problems.append(f"解压后总大小过大：{total} 字节")
    if total / packed > MAX_RATIO and total > 100 * 1024**2:
        problems.append(f"压缩比异常（约 {total // packed} 倍），疑似压缩炸弹")
    seen: set[str] = set()
    for e in entries:
        name = e.name.replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts:
            problems.append(f"危险路径：{e.name}")
        if name.lower() in seen:
            problems.append(f"重复文件名：{e.name}")
        seen.add(name.lower())
    return problems


def test_archive(archive: Path) -> bool:
    """完整性测试：能完整读出每个文件才算通过。"""
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if _is_zip(archive):
        with zipfile.ZipFile(archive) as zf:
            return zf.testzip() is None
    if _is_7z(archive):
        py7zr = _require("py7zr", "py7zr")
        with py7zr.SevenZipFile(archive, "r") as zf:
            return bool(zf.testzip())
    if _is_tar(archive):
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if member.isfile():
                    handle = tf.extractfile(member)
                    if handle is None:
                        return False
                    while handle.read(1024 * 1024):
                        pass
            return True
    raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz")


def sha256_file(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"找不到文件：{path}")
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def smart_extract(archive: Path, output_dir: Path, password: str | None = None) -> Path:
    """智能解压：包里只有一个顶层条目就直接解；多个就建同名文件夹再解。"""
    entries = [e.name.replace("\\", "/").strip("/") for e in inspect_archive(archive)]
    tops = {name.split("/")[0] for name in entries if name}
    if len(tops) <= 1:
        return extract(archive, output_dir, password=password)
    stem = archive.name
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip", ".tar", ".7z"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    target = output_dir / stem
    return extract(archive, target, password=password)


def split_file(path: Path, part_mb: float) -> list[Path]:
    """把大文件切成 .001/.002 分卷，方便传输。"""
    if not path.exists():
        raise FileNotFoundError(f"找不到文件：{path}")
    part_size = int(part_mb * 1024 * 1024)
    if part_size <= 0:
        raise ValueError("分卷大小必须大于 0")
    parts: list[Path] = []
    with path.open("rb") as fh:
        index = 1
        while True:
            chunk = fh.read(part_size)
            if not chunk:
                break
            part = path.with_name(f"{path.name}.{index:03d}")
            part.write_bytes(chunk)
            parts.append(part)
            index += 1
    return parts


def join_parts(first_part: Path, output: Path) -> Path:
    """把 .001/.002 分卷合并回完整文件。"""
    if not first_part.exists():
        raise FileNotFoundError(f"找不到分卷：{first_part}")
    stem = first_part.name.rsplit(".", 1)[0]
    parts = sorted(first_part.parent.glob(f"{stem}.[0-9][0-9][0-9]"))
    if not parts:
        raise ValueError("没找到分卷文件")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as out:
        for part in parts:
            out.write(part.read_bytes())
    return output


def preview_entry(archive: Path, name: str, limit: int = 2000,
                  password: str | None = None) -> str:
    """不解压预览包内文本文件的前 limit 个字符。"""
    data: bytes | None = None
    if _is_zip(archive):
        try:
            import pyzipper
            opener = pyzipper.AESZipFile
        except ImportError:
            opener = zipfile.ZipFile
        with opener(archive) as zf:
            data = zf.read(name, pwd=password.encode() if password else None)
    elif _is_tar(archive):
        with tarfile.open(archive) as tf:
            handle = tf.extractfile(name)
            if handle is None:
                raise ValueError(f"包里没有这个文件：{name}")
            data = handle.read()
    elif _is_7z(archive):
        raise ValueError("7z 预览请先解压，或用 info 查看包内列表")
    else:
        raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz")
    text = data.decode("utf-8", errors="replace")
    return text[:limit]


def run_gui() -> int:
    """简单图形界面（需要系统带 tkinter）。"""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except ImportError:
        print("这台机器没有 tkinter，请用命令行模式。", file=sys.stderr)
        return 1

    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
        root = TkinterDnD.Tk()
        has_dnd = True
    except ImportError:
        root = tk.Tk()
        has_dnd = False
    root.title(f"小狗压缩工具 v{VERSION}")
    root.geometry("460x360")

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

    def do_smart() -> None:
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
            result = smart_extract(Path(archive), Path(output_dir))
            messagebox.showinfo("完成", f"已智能解压到：{result}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))

    def do_info() -> None:
        archive = filedialog.askopenfilename(
            title="选择压缩包",
            filetypes=[("压缩包", "*.zip *.tar *.tar.gz *.tgz"), ("所有文件", "*.*")],
        )
        if not archive:
            return
        try:
            entries = inspect_archive(Path(archive))
            problems = safety_report(Path(archive))
            lines = [f"{e.name}  ({e.size} 字节)" for e in entries[:50]]
            if problems:
                lines.append("\n⚠️ " + "；".join(problems))
            messagebox.showinfo("包内内容", "\n".join(lines) or "空压缩包")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))

    tk.Label(root, text="小狗压缩工具 🐶", font=("", 16, "bold")).pack(pady=18)
    hint = "把文件拖进来压缩，把压缩包拖进来智能解压" if has_dnd else "提示：安装 tkinterdnd2 后支持拖拽"
    tk.Label(root, text=hint).pack(pady=2)
    tk.Button(root, text="压缩文件", width=24, command=do_compress).pack(pady=6)
    tk.Button(root, text="智能解压", width=24, command=do_smart).pack(pady=6)
    tk.Button(root, text="解压文件", width=24, command=do_extract).pack(pady=6)
    tk.Button(root, text="查看包内内容", width=24, command=do_info).pack(pady=6)
    if has_dnd:
        def on_drop(event) -> None:  # noqa: ANN001 - tkinter 事件
            paths = [Path(x) for x in root.tk.splitlist(event.data)]
            archives = [x for x in paths if x.suffix.lower() in {".zip", ".7z", ".tar", ".tgz"}]
            try:
                if archives and len(paths) == 1:
                    out = filedialog.askdirectory(title="选择解压目录")
                    if out:
                        result = smart_extract(archives[0], Path(out))
                        messagebox.showinfo("完成", f"已智能解压到：{result}")
                else:
                    output = filedialog.asksaveasfilename(
                        title="保存压缩包", defaultextension=".zip",
                        filetypes=[("ZIP", "*.zip"), ("7Z", "*.7z"), ("TAR.GZ", "*.tar.gz")],
                    )
                    if output:
                        compress(Path(output), paths)
                        messagebox.showinfo("完成", f"已压缩到：{output}")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("失败", str(exc))

        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", on_drop)
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="小狗压缩工具：压缩 / 解压 / 查看")
    sub = parser.add_subparsers(dest="command", required=True)

    p_compress = sub.add_parser("compress", help="压缩文件或文件夹")
    p_compress.add_argument("output", type=Path, help="输出压缩包，如 out.zip / out.tar.gz")
    p_compress.add_argument("inputs", nargs="+", type=Path, help="要压缩的文件或文件夹")
    p_compress.add_argument("--level", type=int, default=9, help="压缩等级 0-9，默认 9")
    p_compress.add_argument("--password", help="AES 加密密码（zip/7z，需要 pyzipper/py7zr）")

    p_extract = sub.add_parser("extract", help="解压")
    p_extract.add_argument("archive", type=Path)
    p_extract.add_argument("output_dir", type=Path)
    p_extract.add_argument("--password", help="解压密码")

    p_smart = sub.add_parser("smart", help="智能解压（多个顶层文件自动建文件夹）")
    p_smart.add_argument("archive", type=Path)
    p_smart.add_argument("output_dir", type=Path)
    p_smart.add_argument("--password", help="解压密码")

    p_list = sub.add_parser("list", help="查看压缩包内容")
    p_list.add_argument("archive", type=Path)

    p_info = sub.add_parser("info", help="包内大小、压缩率和安全报告")
    p_info.add_argument("archive", type=Path)

    p_test = sub.add_parser("test", help="完整性测试")
    p_test.add_argument("archive", type=Path)

    p_hash = sub.add_parser("hash", help="计算 SHA-256")
    p_hash.add_argument("file", type=Path)

    p_split = sub.add_parser("split", help="分卷切割")
    p_split.add_argument("file", type=Path)
    p_split.add_argument("part_mb", type=float, help="每卷大小（MB）")

    p_join = sub.add_parser("join", help="合并分卷")
    p_join.add_argument("first_part", type=Path)
    p_join.add_argument("output", type=Path)

    p_preview = sub.add_parser("preview", help="预览包内文本文件")
    p_preview.add_argument("archive", type=Path)
    p_preview.add_argument("name", help="包内文件名")
    p_preview.add_argument("--password", help="解压密码")

    sub.add_parser("gui", help="打开图形界面")
    sub.add_parser("version", help="显示版本")

    args = parser.parse_args(argv)
    try:
        if args.command == "compress":
            result = compress(args.output, args.inputs, level=args.level, password=args.password)
            print(f"压缩完成：{result}（{result.stat().st_size} 字节）")
        elif args.command == "extract":
            result = extract(args.archive, args.output_dir, password=args.password)
            print(f"解压完成：{result}")
        elif args.command == "smart":
            result = smart_extract(args.archive, args.output_dir, password=args.password)
            print(f"智能解压完成：{result}")
        elif args.command == "list":
            for name in list_contents(args.archive):
                print(name)
        elif args.command == "info":
            entries = inspect_archive(args.archive)
            total = sum(e.size for e in entries)
            packed = args.archive.stat().st_size
            print(f"文件数：{len(entries)}，解压后：{total} 字节，压缩包：{packed} 字节")
            for e in entries:
                print(f"  {e.name}  {e.size} -> {e.compressed} 字节")
            problems = safety_report(args.archive)
            print("安全检查：" + ("；".join(problems) if problems else "没发现问题 ✅"))
        elif args.command == "test":
            ok = test_archive(args.archive)
            print("完整性测试：" + ("通过 ✅" if ok else "失败 ❌"))
            return 0 if ok else 1
        elif args.command == "hash":
            print(sha256_file(args.file))
        elif args.command == "split":
            parts = split_file(args.file, args.part_mb)
            print(f"分卷完成：{len(parts)} 卷")
            for part in parts:
                print(f"  {part}")
        elif args.command == "join":
            result = join_parts(args.first_part, args.output)
            print(f"合并完成：{result}（{result.stat().st_size} 字节）")
        elif args.command == "preview":
            print(preview_entry(args.archive, args.name, password=args.password))
        elif args.command == "version":
            print(f"小狗压缩工具 v{VERSION}")
        elif args.command == "gui":
            return run_gui()
    except (FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
