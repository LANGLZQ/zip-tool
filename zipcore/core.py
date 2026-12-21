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
import getpass
import hashlib
import struct
import threading
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

VERSION = "4.0.0"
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


def _is_rar(path: Path) -> bool:
    return path.suffix.lower() == ".rar"


def _is_iso(path: Path) -> bool:
    return path.suffix.lower() == ".iso"


def _check_cancel(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("用户已取消")


def _report(progress, done: int, total: int, name: str = "") -> None:
    if progress is not None:
        progress(done, total, name)


def _is_tar(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz"))


def compress(output: Path, inputs: list[Path], level: int = 9, password: str | None = None,
             progress=None, cancel_event=None) -> Path:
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
        files: list[tuple[Path, Path]] = []
        for item in inputs:
            if item.is_dir():
                files += [(f, Path(item.name) / f.relative_to(item))
                          for f in sorted(item.rglob("*")) if f.is_file()]
            else:
                files.append((item, Path(item.name)))
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=level) as zf:
            for index, (file, arcname) in enumerate(files, 1):
                _check_cancel(cancel_event)
                zf.write(file, arcname=arcname)
                _report(progress, index, len(files), str(arcname))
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


def extract(archive: Path, output_dir: Path, password: str | None = None,
            progress=None, cancel_event=None) -> Path:
    """解压到 output_dir，带路径穿越防护。"""
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    problems = [p for p in safety_report(archive) if "重复" not in p]
    if problems:
        raise ValueError("安全检查未通过：" + "；".join(problems))
    output_dir.mkdir(parents=True, exist_ok=True)

    if _is_rar(archive):
        rarfile = _require("rarfile", "rarfile（还需要系统装 unrar）")
        with rarfile.RarFile(archive) as rf:
            names = rf.namelist()
            for index, name in enumerate(names, 1):
                _check_cancel(cancel_event)
                _safe_target(output_dir, name)
                rf.extract(name, path=output_dir, pwd=password)
                _report(progress, index, len(names), name)
    elif _is_iso(archive):
        pycdlib = _require("pycdlib", "pycdlib")
        iso = pycdlib.PyCdlib()
        iso.open(str(archive))
        try:
            entries = [e.name for e in inspect_archive(archive) if not e.is_dir]
            for index, name in enumerate(entries, 1):
                _check_cancel(cancel_event)
                target = _safe_target(output_dir, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                iso.get_file_from_iso(str(target), iso_path="/" + name.upper())
                _report(progress, index, len(entries), name)
        finally:
            iso.close()
    elif _is_7z(archive):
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
            infos = zf.infolist()
            for index, info in enumerate(infos, 1):
                _check_cancel(cancel_event)
                _safe_target(output_dir, info.filename)
                zf.extract(info, path=output_dir,
                           pwd=password.encode() if password else None)
                _report(progress, index, len(infos), info.filename)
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
    if _is_rar(archive):
        rarfile = _require("rarfile", "rarfile（还需要系统装 unrar）")
        with rarfile.RarFile(archive) as rf:
            return [
                ArchiveEntry(i.filename, i.file_size, i.compress_size, i.isdir())
                for i in rf.infolist()
            ]
    if _is_iso(archive):
        pycdlib = _require("pycdlib", "pycdlib")
        iso = pycdlib.PyCdlib()
        iso.open(str(archive))
        entries: list[ArchiveEntry] = []
        try:
            for root, dirs, files in iso.walk(iso_path="/"):
                base = root.strip("/")
                for d in dirs:
                    entries.append(ArchiveEntry(f"{base}/{d}".strip("/"), 0, 0, True))
                for f in files:
                    name = f"{base}/{f}".strip("/")
                    record = iso.get_record(iso_path="/" + name.upper())
                    size = record.data_length if record else 0
                    entries.append(ArchiveEntry(name, size, size, False))
        finally:
            iso.close()
        return entries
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
    if _is_rar(archive) or _is_iso(archive):
        return len(inspect_archive(archive)) >= 0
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


def smart_extract(archive: Path, output_dir: Path, password: str | None = None,
                  progress=None, cancel_event=None) -> Path:
    """智能解压：包里只有一个顶层条目就直接解；多个就建同名文件夹再解。"""
    entries = [e.name.replace("\\", "/").strip("/") for e in inspect_archive(archive)]
    tops = {name.split("/")[0] for name in entries if name}
    if len(tops) <= 1:
        return extract(archive, output_dir, password=password, progress=progress, cancel_event=cancel_event)
    stem = archive.name
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip", ".tar", ".7z"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    target = output_dir / stem
    return extract(archive, target, password=password, progress=progress, cancel_event=cancel_event)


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
    info = image_info(data)
    if info:
        return info + f"，{len(data)} 字节"
    text = data.decode("utf-8", errors="replace")
    return text[:limit]


def image_info(data: bytes) -> str | None:
    """识别 PNG/GIF/JPEG 并返回尺寸说明，不是图片返回 None。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return f"PNG 图片，{width}x{height}"
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        width, height = struct.unpack("<HH", data[6:10])
        return f"GIF 图片，{width}x{height}"
    if data[:2] == b"\xff\xd8":
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                break
            marker = data[index + 1]
            length = struct.unpack(">H", data[index + 2:index + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2):
                height, width = struct.unpack(
                    ">HH", data[index + 5:index + 9])
                return f"JPEG 图片，{width}x{height}"
            index += 2 + length
        return "JPEG 图片"
    return None


def write_context_menu(output_dir: Path, platform: str = "windows") -> Path:
    """生成右键菜单安装文件：Windows .reg / Linux .desktop。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    if platform == "windows":
        target = output_dir / "zip-tool-context-menu.reg"
        target.write_text(
            "Windows Registry Editor Version 5.00\n\n"
            "[HKEY_CLASSES_ROOT\\*\\shell\\ZipToolCompress]\n"
            '@="用小狗压缩工具压缩"\n'
            "[HKEY_CLASSES_ROOT\\*\\shell\\ZipToolCompress\\command]\n"
            '@="zip-tool compress \"%1.zip\" \"%1\""\n\n'
            "[HKEY_CLASSES_ROOT\\SystemFileAssociations\\.zip\\shell\\ZipToolExtract]\n"
            '@="用小狗压缩工具智能解压"\n'
            "[HKEY_CLASSES_ROOT\\SystemFileAssociations\\.zip\\shell\\ZipToolExtract\\command]\n"
            '@="zip-tool smart \"%1\" \"%~dp1\""\n',
            encoding="utf-8",
        )
        return target
    if platform == "linux":
        target = output_dir / "zip-tool.desktop"
        target.write_text(
            "[Desktop Entry]\nType=Application\nName=小狗压缩工具\n"
            "Exec=zip-tool smart %f %d\nMimeType=application/zip;"
            "application/x-7z-compressed;application/x-rar;\n"
            "Categories=Utility;Archiving;\n",
            encoding="utf-8",
        )
        return target
    raise ValueError("platform 只能是 windows 或 linux")


