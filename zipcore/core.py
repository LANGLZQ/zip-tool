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
    python3 zip_tool.py repair 损坏.zip 抢救.zip   # 中央目录损坏时抢救条目
    python3 zip_tool.py batch-extract 输出目录 包1.zip 包2.tar.gz
    python3 zip_tool.py images 包.zip            # 不解压列出包内图片及尺寸
    python3 zip_tool.py image-convert 输出目录 图1.png --format webp --quality 85
    python3 zip_tool.py browse 目录                # 文件管理器式浏览
    python3 zip_tool.py clipboard-compress 输出.zip  # 粘贴剪贴板里的文件列表压缩
    python3 zip_tool.py comment 包.zip --set "备注"  # 压缩包注释/笔记
    python3 zip_tool.py duplicates 目录           # 查找重复文件（学 PeaZip）
    python3 zip_tool.py search 包.zip 关键词 --content  # 包内搜索（学 PeaZip/好压）
    python3 zip_tool.py checksum-create 清单.sha256 文件夹  # 校验清单
    python3 zip_tool.py compress-separate 输出目录 文件1 文件2  # 分别压缩
"""

from __future__ import annotations

import base64
import fnmatch
import bz2
import gzip
import hashlib
import hmac
import json
import lzma
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import stat
import struct
import tempfile
import threading
import time
import zlib
import tarfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

VERSION = "5.5.0"
# 解压安全上限：防压缩炸弹把磁盘写满
MAX_EXTRACT_BYTES = 20 * 1024**3
MAX_EXTRACT_FILES = 100_000
MAX_RATIO = 1000  # 解压后/压缩前 超过这个倍数视为可疑


def _is_zip(path: Path) -> bool:
    return path.suffix.lower() == ".zip"


def _is_7z(path: Path) -> bool:
    return path.suffix.lower() == ".7z"


class MissingDependencyError(ValueError):
    """缺可选依赖：和"包损坏"区分开，提示用户装包而不是误报损坏。"""


def _require(module: str, package: str, note: str = ""):
    try:
        return __import__(module)
    except ImportError as exc:
        raise MissingDependencyError(
            f"这个功能需要安装 {package}{note}：pip install {package}"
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


_SINGLE_SUFFIXES = {".gz": "gzip", ".bz2": "bzip2", ".xz": "xz",
                    ".zst": "zstd", ".zstd": "zstd", ".br": "brotli"}


def _single_format(path: Path) -> str | None:
    """单文件压缩格式（.gz/.bz2/.xz/.zst/.br），tar 复合后缀不算。"""
    if _is_tar(path):
        return None
    return _SINGLE_SUFFIXES.get(path.suffix.lower())


def _single_stem(path: Path) -> str:
    return path.name[: -len(path.suffix)] or "output"


def decode_zip_name(info: zipfile.ZipInfo) -> str:
    """修复中文乱码：UTF-8 标志未置位时，条目名多半是 GBK 字节被按 cp437 读的。"""
    name = info.filename
    if info.flag_bits & 0x800:  # 已标明 UTF-8
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    if all(byte < 0x80 for byte in raw):
        return name
    try:
        decoded = raw.decode("gbk")
    except UnicodeDecodeError:
        return name
    # 解出汉字才采信，避免把西欧字符误转
    if any("\u4e00" <= ch <= "\u9fff" for ch in decoded):
        return decoded
    return name


class _BrotliWriter:
    """brotli 流式写入：接口与 gzip.open 的文件对象保持一致。"""

    def __init__(self, path: Path, level: int):
        brotli = _require("brotli", "brotli")  # 先确认装了，再建文件
        self._fh = path.open("wb")
        # 本工具等级 0-9，brotli quality 0-11，按比例映射
        self._comp = brotli.Compressor(quality=round(level * 11 / 9))

    def write(self, data: bytes) -> int:
        chunk = self._comp.process(data)
        if chunk:
            self._fh.write(chunk)
        return len(data)

    def close(self) -> None:
        try:
            tail = self._comp.finish()
            if tail:
                self._fh.write(tail)
        finally:
            self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _BrotliReader:
    """brotli 流式读取；数据截断/损坏时明确报错，不静默返回半截内容。"""

    def __init__(self, path: Path):
        brotli = _require("brotli", "brotli")
        self._fh = path.open("rb")
        self._decomp = brotli.Decompressor()
        self._buffer = b""
        self._input_done = False

    def read(self, size: int = -1) -> bytes:
        while not self._input_done and (size < 0 or len(self._buffer) < size):
            chunk = self._fh.read(64 * 1024)
            if not chunk:
                self._input_done = True
                if not self._decomp.is_finished():
                    raise ValueError("brotli 数据损坏或被截断，无法完整解压")
                break
            self._buffer += self._decomp.process(chunk)
        if size < 0:
            data, self._buffer = self._buffer, b""
        else:
            data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def close(self) -> None:
        self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _open_single_read(path: Path):
    fmt = _single_format(path)
    if fmt == "gzip":
        return gzip.open(path, "rb")
    if fmt == "bzip2":
        return bz2.open(path, "rb")
    if fmt == "xz":
        return lzma.open(path, "rb")
    if fmt == "zstd":
        zstandard = _require("zstandard", "zstandard")
        return zstandard.open(path, "rb")
    if fmt == "brotli":
        return _BrotliReader(path)
    raise ValueError(f"不是单文件压缩格式：{path}")


def _open_single_write(path: Path, level: int):
    fmt = _single_format(path)
    level = max(0, min(9, level))
    if fmt == "gzip":
        return gzip.open(path, "wb", compresslevel=level)
    if fmt == "bzip2":
        return bz2.open(path, "wb", compresslevel=max(1, level))
    if fmt == "xz":
        return lzma.open(path, "wb", preset=level)
    if fmt == "zstd":
        zstandard = _require("zstandard", "zstandard")
        cctx = zstandard.ZstdCompressor(level=max(1, level * 2))
        return zstandard.open(path, "wb", cctx=cctx)
    if fmt == "brotli":
        return _BrotliWriter(path, level)
    raise ValueError(f"不是单文件压缩格式：{path}")


# 系统垃圾文件（学 Keka 排除 macOS 资源叉/.DS_Store）：跨平台发包时
# 这些只会让接收方看到一堆无用文件，--clean-junk 时一律不进包。
JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini", ".spotlight-v100",
              ".trashes", ".fseventsd", "$recycle.bin",
              "system volume information", "__macosx", "__pycache__"}
JUNK_SUFFIXES = (".pyc", ".pyo")


def _is_junk_arcname(arcname: str) -> bool:
    parts = [part for part in arcname.replace("\\", "/").split("/") if part]
    for part in parts:
        low = part.lower()
        if low in JUNK_NAMES or low.startswith("._"):
            return True
    return bool(parts) and parts[-1].lower().endswith(JUNK_SUFFIXES)


def _matches_exclude(arcname: str, patterns: list[str]) -> bool:
    """排除规则匹配（学 PeaZip 排除过滤）：支持 *.log、文件夹名、
    docs/*.tmp、build/ 这类写法；不带斜杠的规则匹配任意一层名字。"""
    name = arcname.replace("\\", "/").strip("/")
    parts = name.split("/")
    for raw in patterns:
        pattern = raw.replace("\\", "/").strip()
        if not pattern:
            continue
        if pattern.endswith("/"):
            prefix = pattern.rstrip("/")
            if name == prefix or name.startswith(prefix + "/") or \
                    any(part == prefix for part in parts):
                return True
            continue
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(parts[-1], pattern):
            return True
        if "/" not in pattern and any(
                fnmatch.fnmatch(part, pattern) for part in parts):
            return True
        # docs/*.tmp 也应排除 docs/sub/x.tmp 吗？不：通配语义保持直白，
        # 想排除整棵子树写 docs/，想按扩展名写 *.tmp。
    return False


def _should_exclude(arcname: str, exclude: list[str] | None,
                    clean_junk: bool) -> bool:
    return ((clean_junk and _is_junk_arcname(arcname))
            or _matches_exclude(arcname, exclude or []))


def _collect_files(inputs: list[Path], exclude: list[str] | None = None,
                   clean_junk: bool = False) -> list[tuple[Path, Path]]:
    files: list[tuple[Path, Path]] = []
    for item in inputs:
        if item.is_dir():
            for f in sorted(item.rglob("*")):
                if not f.is_file():
                    continue
                arcname = Path(item.name) / f.relative_to(item)
                if not _should_exclude(str(arcname), exclude, clean_junk):
                    files.append((f, arcname))
        elif not _should_exclude(item.name, exclude, clean_junk):
            files.append((item, Path(item.name)))
    return files


def _deflate_one(job):
    """并行预压缩单个文件：返回 (arcname, 原始大小, crc, deflate 数据, mtime)。"""
    file, arcname, level = job
    data = file.read_bytes()
    comp = zlib.compressobj(level, zlib.DEFLATED, -15)
    packed = comp.compress(data) + comp.flush()
    return arcname, len(data), zlib.crc32(data), packed, file.stat().st_mtime


def _write_zip_parallel(output: Path, files, level: int, workers: int,
                        progress, cancel_event) -> None:
    """多线程预压缩 + 主线程按序写 zip（手动写本地头/中央目录）。"""
    results: dict[int, tuple] = {}
    jobs = [(f, a, level) for f, a in files]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_deflate_one, job): i for i, job in enumerate(jobs)}
        done = 0
        for future in as_completed(futures):
            _check_cancel(cancel_event)
            results[futures[future]] = future.result()
            done += 1
            _report(progress, done, len(files), str(results[futures[future]][0]))
    central = []
    with output.open("wb") as fh:
        for index in range(len(files)):
            arcname, size, crc, packed, mtime = results[index]
            name = str(arcname).replace("\\", "/")
            encoded = name.encode("utf-8")
            flags = 0x800 if any(b > 0x7F for b in encoded) else 0
            stamp = time.localtime(mtime)
            dos_time = (stamp.tm_hour << 11) | (stamp.tm_min << 5) | (stamp.tm_sec // 2)
            dos_date = ((max(1980, stamp.tm_year) - 1980) << 9) | (stamp.tm_mon << 5) | stamp.tm_mday
            offset = fh.tell()
            fh.write(struct.pack(
                "<IHHHHHIIIHH", 0x04034B50, 20, flags, 8, dos_time, dos_date,
                crc, len(packed), size, len(encoded), 0))
            fh.write(encoded)
            fh.write(packed)
            central.append((encoded, flags, dos_time, dos_date, crc,
                            len(packed), size, offset))
        cd_start = fh.tell()
        for encoded, flags, dos_time, dos_date, crc, csize, size, offset in central:
            fh.write(struct.pack(
                "<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, flags, 8,
                dos_time, dos_date, crc, csize, size, len(encoded),
                0, 0, 0, 0, 0o100644 << 16, offset))
            fh.write(encoded)
        fh.write(struct.pack(
            "<IHHHHIIH", 0x06054B50, 0, 0, len(central), len(central),
            fh.tell() - cd_start, cd_start, 0))


def compress(output: Path, inputs: list[Path], level: int = 9, password: str | None = None,
             progress=None, cancel_event=None, workers: int | None = None,
             comment: str | None = None, exclude: list[str] | None = None,
             clean_junk: bool = False) -> Path:
    """把文件/文件夹压缩到 output，自动按后缀选格式。

    comment 是压缩包注释/笔记（学 Bandizip/WinRAR），目前只有 .zip
    格式有标准注释字段；给其他格式传 comment 会明确报错，不静默丢弃。
    exclude 是排除规则列表（如 ["*.log", "build/"]，学 PeaZip 过滤）；
    clean_junk 排除 .DS_Store/__MACOSX/Thumbs.db 等系统垃圾（学 Keka）。
    过滤后一个文件都不剩时明确报错，不生成误导性的空包。
    """
    if comment is not None and not _is_zip(output):
        raise ValueError("压缩包注释目前只支持 .zip（其他格式没有标准注释字段）")
    if not inputs:
        raise ValueError("至少要给一个要压缩的文件或文件夹")
    for item in inputs:
        if not item.exists():
            raise FileNotFoundError(f"找不到：{item}")
    output.parent.mkdir(parents=True, exist_ok=True)

    if _single_format(output):
        if password:
            raise ValueError("gzip/bzip2/xz/zstd/brotli 不支持密码加密，请用 .zip 或 .7z")
        if len(inputs) != 1 or inputs[0].is_dir():
            raise ValueError("gzip/bzip2/xz/zstd/brotli 只能压缩单个文件；多个文件请先打包成 .tar 再压缩，或用 .zip")
        if _should_exclude(inputs[0].name, exclude, clean_junk):
            raise ValueError("这个文件被排除规则/系统垃圾过滤排除了，没有可压缩的内容")
        _check_cancel(cancel_event)
        with inputs[0].open("rb") as src, _open_single_write(output, level) as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        _report(progress, 1, 1, inputs[0].name)
    elif _is_7z(output):
        py7zr = _require("py7zr", "py7zr")
        filtered = _collect_files(inputs, exclude, clean_junk) \
            if (exclude or clean_junk) else None
        if filtered is not None and not filtered:
            raise ValueError("排除后没有可压缩的文件（检查 --exclude/--clean-junk）")
        with py7zr.SevenZipFile(output, "w", password=password) as archive:
            if filtered is not None:
                for file, arcname in filtered:
                    _check_cancel(cancel_event)
                    archive.write(file, arcname=str(arcname))
            else:
                for item in inputs:
                    archive.writeall(item, arcname=item.name)
    elif _is_zip(output) and password:
        pyzipper = _require("pyzipper", "pyzipper")
        files = _collect_files(inputs, exclude, clean_junk)
        if (exclude or clean_junk) and not files:
            raise ValueError("排除后没有可压缩的文件（检查 --exclude/--clean-junk）")
        with pyzipper.AESZipFile(
            output, "w", compression=pyzipper.ZIP_DEFLATED,
            encryption=pyzipper.WZ_AES,
        ) as zf:
            zf.setpassword(password.encode())
            for file, arcname in files:
                _check_cancel(cancel_event)
                zf.write(file, arcname=arcname)
    elif _is_zip(output):
        level = max(0, min(9, level))
        files = _collect_files(inputs, exclude, clean_junk)
        if (exclude or clean_junk) and not files:
            raise ValueError("排除后没有可压缩的文件（检查 --exclude/--clean-junk）")
        if workers is None:
            workers = min(8, os.cpu_count() or 1)
        # 并行路径把文件读进内存，超大文件走串行流式更稳
        parallel_ok = (
            workers > 1 and len(files) > 1
            and all(f.stat().st_size <= 512 * 1024**2 for f, _ in files)
            and sum(f.stat().st_size for f, _ in files) <= 4 * 1024**3
        )
        if parallel_ok:
            try:
                _write_zip_parallel(output, files, level, workers, progress, cancel_event)
            except InterruptedError:
                output.unlink(missing_ok=True)
                raise
        else:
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
        filtered = _collect_files(inputs, exclude, clean_junk) \
            if (exclude or clean_junk) else None
        if filtered is not None and not filtered:
            raise ValueError("排除后没有可压缩的文件（检查 --exclude/--clean-junk）")
        with tarfile.open(output, mode) as tf:
            if filtered is not None:
                for file, arcname in filtered:
                    _check_cancel(cancel_event)
                    tf.add(file, arcname=str(arcname))
            else:
                for item in inputs:
                    tf.add(item, arcname=item.name)
    else:
        raise ValueError("输出文件后缀必须是 .zip、.7z、.tar、.tar.gz、.tgz、.gz、.bz2、.xz、.zst 或 .br")
    if comment is not None:
        set_archive_comment(output, comment)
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

    if _single_format(archive):
        if password:
            raise ValueError("gzip/bzip2/xz/zstd/brotli 没有密码，请去掉 --password")
        _check_cancel(cancel_event)
        target = _safe_target(output_dir, _single_stem(archive))
        target.parent.mkdir(parents=True, exist_ok=True)
        with _open_single_read(archive) as src, target.open("wb") as dst:
            while True:
                _check_cancel(cancel_event)
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
        _report(progress, 1, 1, target.name)
    elif _is_rar(archive):
        rarfile = _require("rarfile", "rarfile", note="（还需要系统装 unrar）")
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
            for entry in zf.list():
                _safe_target(output_dir, entry.filename)
                if getattr(entry, "is_symlink", False):
                    raise ValueError(f"不安全的链接，已拒绝解压：{entry.filename}")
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
                name = decode_zip_name(info)
                if info.create_system == 3 and stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError(f"不安全的链接，已拒绝解压：{name}")
                target = _safe_target(output_dir, name)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, pwd=password.encode() if password else None) as src, \
                            target.open("wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                _report(progress, index, len(infos), name)
    elif _is_tar(archive):
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                _safe_target(output_dir, member.name)
                if member.issym() or member.islnk():
                    raise ValueError(f"不安全的链接，已拒绝解压：{member.name}")
            tf.extractall(output_dir, filter="data")
    else:
        raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz、.gz、.bz2、.xz、.zst、.br、.rar、.iso")
    return output_dir


def list_contents(archive: Path) -> list[str]:
    return [e.name for e in inspect_archive(archive)]


@dataclass
class ArchiveEntry:
    name: str
    size: int          # 解压后大小
    compressed: int    # 压缩后大小（tar 无单文件压缩大小时等于 size）
    is_dir: bool = False
    is_link: bool = False  # 符号链接/硬链接条目：解压可能逃逸，一律拒绝


def inspect_archive(archive: Path) -> list[ArchiveEntry]:
    """不解压，先看包里有什么、多大。"""
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if _is_zip(archive):
        with zipfile.ZipFile(archive) as zf:
            return [
                ArchiveEntry(
                    decode_zip_name(i), i.file_size, i.compress_size, i.is_dir(),
                    # Unix 符号链接在 zip 里是 mode 为 S_IFLNK 的条目，内容是目标路径
                    i.create_system == 3
                    and stat.S_ISLNK(i.external_attr >> 16),
                )
                for i in zf.infolist()
            ]
    if _single_format(archive):
        size = 0
        with _open_single_read(archive) as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
        return [ArchiveEntry(_single_stem(archive), size, archive.stat().st_size, False)]
    if _is_7z(archive):
        py7zr = _require("py7zr", "py7zr")
        with py7zr.SevenZipFile(archive, "r") as zf:
            return [
                ArchiveEntry(
                    i.filename,
                    i.uncompressed or 0,
                    i.compressed or 0,
                    bool(i.is_directory),
                    bool(getattr(i, "is_symlink", False)),
                )
                for i in zf.list()
            ]
    if _is_rar(archive):
        rarfile = _require("rarfile", "rarfile", note="（还需要系统装 unrar）")
        with rarfile.RarFile(archive) as rf:
            return [
                ArchiveEntry(
                    i.filename, i.file_size, i.compress_size, i.isdir(),
                    bool(i.is_symlink()) if callable(getattr(i, "is_symlink", None))
                    else bool(getattr(i, "is_symlink", False)),
                )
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
                ArchiveEntry(m.name, m.size, m.size, m.isdir(),
                             m.issym() or m.islnk())
                for m in tf.getmembers()
            ]
    raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz、.gz、.bz2、.xz、.zst、.br、.rar、.iso")


def safety_report(archive: Path,
                  entries: list[ArchiveEntry] | None = None) -> list[str]:
    """解压前安全检查，返回问题列表；空列表表示没发现问题。

    entries 可传入已 inspect_archive 的结果，避免重复扫描包
    （单文件格式 inspect 要整包解压一遍，重复扫很浪费）。
    """
    problems: list[str] = []
    if entries is None:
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
        if e.is_link:
            problems.append(f"链接条目（解压可能逃逸输出目录）：{e.name}")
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
    if _single_format(archive):
        try:
            with _open_single_read(archive) as fh:
                while fh.read(1024 * 1024):
                    pass
            return True
        except MissingDependencyError:
            raise  # 缺可选依赖（如 brotli）要明确提示，不是包损坏
        except Exception:  # noqa: BLE001 - 损坏的单文件包
            return False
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
    raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz、.gz、.bz2、.xz、.zst、.br、.rar、.iso")


def sha256_file(path: Path) -> str:
    return hash_file(path, "sha256")


def _archive_stem(archive: Path) -> str:
    """压缩包去掉格式后缀后的名字，用作智能解压/批量解压的子目录名。"""
    stem = archive.name
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip", ".tar",
                   ".7z", ".gz", ".bz2", ".xz", ".zst", ".zstd", ".br",
                   ".rar", ".iso"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    stem = Path(stem).name.strip()
    return stem if stem not in ("", ".", "..") else "archive"


def smart_extract(archive: Path, output_dir: Path, password: str | None = None,
                  progress=None, cancel_event=None) -> Path:
    """智能解压：包里只有一个顶层条目就直接解；多个就建同名文件夹再解。"""
    entries = [e.name.replace("\\", "/").strip("/") for e in inspect_archive(archive)]
    tops = {name.split("/")[0] for name in entries if name}
    if len(tops) <= 1:
        return extract(archive, output_dir, password=password, progress=progress, cancel_event=cancel_event)
    target = output_dir / _archive_stem(archive)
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
            # 流式写分卷：分卷设得再大也不整卷读进内存
            part = path.with_name(f"{path.name}.{index:03d}")
            written = 0
            with part.open("wb") as out:
                while written < part_size:
                    chunk = fh.read(min(1024 * 1024, part_size - written))
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
            if written == 0:
                part.unlink(missing_ok=True)
                break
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
        for part in parts:  # 流式合并，大分卷不整卷读进内存
            with part.open("rb") as fh:
                shutil.copyfileobj(fh, out, 1024 * 1024)
    return output


# ---------------------------------------------------------------- 图片
# 学 HoneyView/Bandizip：不解压先看包内图片；学 HoneyView/ImageGlass：
# 批量转换格式 + 缩放压缩。尺寸识别只用标准库解析文件头（无 Pillow 也能
# 列包内图片），真正的转换/压缩才需要可选依赖 Pillow，缺失时明确提示。

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
                    ".tif", ".tiff", ".ico", ".avif"}
# 输出格式：用户写法 -> (Pillow 格式名, 文件后缀)
IMAGE_OUTPUT_FORMATS = {
    "jpg": ("JPEG", ".jpg"), "jpeg": ("JPEG", ".jpg"),
    "png": ("PNG", ".png"), "webp": ("WEBP", ".webp"),
    "bmp": ("BMP", ".bmp"), "gif": ("GIF", ".gif"),
    "tiff": ("TIFF", ".tiff"), "tif": ("TIFF", ".tiff"),
}
_IMAGE_HEAD_BYTES = 1024 * 1024  # 读图片头识别尺寸的上限，不整图读入


def image_dimensions(data: bytes) -> tuple[str, int, int] | None:
    """只解析文件头识别图片格式与尺寸（PNG/GIF/JPEG/BMP/WebP/TIFF）。

    不是图片或头不完整返回 None。纯标准库，无 Pillow 也能用。
    """
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return "PNG", width, height
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        width, height = struct.unpack("<HH", data[6:10])
        return "GIF", width, height
    if data[:2] == b"\xff\xd8":  # JPEG：逐个跳过标记段找 SOF
        index = 2
        while index + 4 <= len(data):
            if data[index] != 0xFF:
                break
            marker = data[index + 1]
            while marker == 0xFF and index + 2 < len(data):  # 填充字节
                index += 1
                marker = data[index + 1]
            if marker in (0x01,) or 0xD0 <= marker <= 0xD9:
                index += 2  # 无长度字段的标记（TEM/RSTn/SOI/EOI）
                continue
            length = struct.unpack(">H", data[index + 2:index + 4])[0]
            if length < 2:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3) and index + 9 <= len(data):
                height, width = struct.unpack(">HH", data[index + 5:index + 9])
                return "JPEG", width, height
            index += 2 + length
        return None
    if data[:2] == b"BM" and len(data) >= 26:  # BMP
        dib_size = struct.unpack("<I", data[14:18])[0]
        if dib_size >= 40:
            width, height = struct.unpack("<ii", data[18:26])
            return "BMP", width, abs(height)
        if dib_size == 12:
            width, height = struct.unpack("<HH", data[18:22])
            return "BMP", width, height
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X":  # 扩展格式：画布宽高-1 各 24 位小端
            width = 1 + int.from_bytes(data[24:27], "little")
            height = 1 + int.from_bytes(data[27:30], "little")
            return "WebP", width, height
        if chunk == b"VP8L" and data[20] == 0x2F:  # 无损：14 位宽高打包
            bits = int.from_bytes(data[21:25], "little")
            return "WebP", 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
        if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":  # 有损
            width = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            height = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return "WebP", width, height
        return None
    if data[:4] in (b"II*\x00", b"MM\x00*") and len(data) >= 8:  # TIFF
        endian = "<" if data[:2] == b"II" else ">"
        ifd = struct.unpack(endian + "I", data[4:8])[0]
        if ifd + 2 > len(data):
            return None
        count = struct.unpack(endian + "H", data[ifd:ifd + 2])[0]
        width = height = 0
        for i in range(count):
            entry = ifd + 2 + i * 12
            if entry + 12 > len(data):
                break
            tag, kind = struct.unpack(endian + "HH", data[entry:entry + 4])
            if tag not in (256, 257):  # ImageWidth / ImageLength
                continue
            if kind == 3:  # SHORT
                value = struct.unpack(endian + "H", data[entry + 8:entry + 10])[0]
            elif kind == 4:  # LONG
                value = struct.unpack(endian + "I", data[entry + 8:entry + 12])[0]
            else:
                continue
            if tag == 256:
                width = value
            else:
                height = value
        if width and height:
            return "TIFF", width, height
    return None


def image_info(data: bytes) -> str | None:
    """识别图片并返回尺寸说明，不是图片返回 None。"""
    found = image_dimensions(data)
    if found:
        fmt, width, height = found
        return f"{fmt} 图片，{width}x{height}"
    if data[:2] == b"\xff\xd8":
        return "JPEG 图片"
    return None


def _zip_opener():
    try:
        import pyzipper
        return pyzipper.AESZipFile
    except ImportError:
        return zipfile.ZipFile


def read_archive_entry(archive: Path, name: str, password: str | None = None,
                       limit: int | None = None) -> bytes:
    """不解压整包，读出包内单个条目的内容（limit 限制最多读多少字节）。

    支持 zip/tar/单文件/7z/rar/iso。条目不存在抛 ValueError；
    加密条目密码不对时把底层异常原样抛出，由调用方提示。
    """
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    cap = limit if limit is not None else MAX_EXTRACT_BYTES
    if _single_format(archive):
        with _open_single_read(archive) as fh:
            return fh.read(cap)
    if _is_zip(archive):
        with _zip_opener()(archive) as zf:
            match = next(
                (i for i in zf.infolist()
                 if decode_zip_name(i) == name or i.filename == name), None)
            if match is None:
                raise ValueError(f"包里没有这个文件：{name}")
            with zf.open(match, pwd=password.encode() if password else None) as fh:
                return fh.read(cap)
    if _is_tar(archive):
        with tarfile.open(archive) as tf:
            member = next(
                (m for m in tf.getmembers()
                 if m.name in (name, "./" + name) and m.isfile()), None)
            handle = tf.extractfile(member) if member else None
            if handle is None:
                raise ValueError(f"包里没有这个文件：{name}")
            return handle.read(cap)
    if _is_7z(archive):
        py7zr = _require("py7zr", "py7zr")
        _safe_target(Path(tempfile.gettempdir()), name)  # 先验路径安全
        with tempfile.TemporaryDirectory(prefix="zip-tool-entry-") as tmp:
            with py7zr.SevenZipFile(archive, "r", password=password) as zf:
                if name not in zf.getnames():
                    raise ValueError(f"包里没有这个文件：{name}")
                zf.extract(path=tmp, targets=[name])
            target = _safe_target(Path(tmp), name)
            with target.open("rb") as fh:
                return fh.read(cap)
    if _is_rar(archive):
        rarfile = _require("rarfile", "rarfile", note="（还需要系统装 unrar）")
        with rarfile.RarFile(archive) as rf:
            if name not in rf.namelist():
                raise ValueError(f"包里没有这个文件：{name}")
            return rf.read(name, pwd=password)[:cap]
    if _is_iso(archive):
        pycdlib = _require("pycdlib", "pycdlib")
        _safe_target(Path(tempfile.gettempdir()), name)
        iso = pycdlib.PyCdlib()
        iso.open(str(archive))
        try:
            with tempfile.TemporaryDirectory(prefix="zip-tool-entry-") as tmp:
                target = Path(tmp) / "entry.bin"
                try:
                    iso.get_file_from_iso(str(target),
                                          iso_path="/" + name.upper())
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(f"包里没有这个文件：{name}") from exc
                with target.open("rb") as fh:
                    return fh.read(cap)
        finally:
            iso.close()
    raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz、.gz、.bz2、.xz、.zst、.br、.rar、.iso")


def preview_entry(archive: Path, name: str, limit: int = 2000,
                  password: str | None = None) -> str:
    """不解压预览包内文件：图片报尺寸，文本看前 limit 个字符。

    只读文件头（上限约 max(limit*4, 64KB)），包内有再大的文件
    也不会整文件读进内存。
    """
    data = read_archive_entry(archive, name, password=password,
                              limit=max(limit * 4, 65536))
    info = image_info(data)
    if info:
        return info
    return data.decode("utf-8", errors="replace")[:limit]


@dataclass
class ArchiveImage:
    """包内一张图片：名字、大小，以及能识别时的格式与尺寸。"""

    name: str
    size: int
    compressed: int
    format: str | None = None
    width: int | None = None
    height: int | None = None

    def describe(self) -> str:
        dims = f"{self.width}x{self.height}" if self.width else "尺寸未知"
        fmt = f"{self.format} " if self.format else ""
        return f"{self.name}  {fmt}{dims}  {self.size} 字节"


def _image_heads(archive: Path, names: list[str],
                 password: str | None) -> dict[str, bytes]:
    """批量读图片头；tar 顺序读一遍，避免每张图从头解压。"""
    heads: dict[str, bytes] = {}
    if _is_tar(archive):
        wanted = set(names)
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                clean = member.name[2:] if member.name.startswith("./") else member.name
                if clean in wanted and member.isfile():
                    handle = tf.extractfile(member)
                    if handle is not None:
                        heads[clean] = handle.read(_IMAGE_HEAD_BYTES)
        return heads
    for name in names:
        try:
            heads[name] = read_archive_entry(
                archive, name, password=password, limit=_IMAGE_HEAD_BYTES)
        except Exception:  # noqa: BLE001 - 加密/损坏的图尺寸未知，不中断列表
            heads[name] = b""
    return heads


def list_archive_images(archive: Path,
                        password: str | None = None) -> list[ArchiveImage]:
    """不解压列出包内所有图片及尺寸（学 HoneyView 看包内图）。

    按后缀认图；单文件包（如 photo.png.gz）内层名没后缀时嗅探文件头。
    加密/损坏导致读不到头的图片仍会列出，只是尺寸未知，不崩溃。
    """
    entries = [e for e in inspect_archive(archive) if not e.is_dir]
    images = [e for e in entries
              if Path(e.name).suffix.lower() in IMAGE_EXTENSIONS]
    if not images and _single_format(archive) and entries:
        head = read_archive_entry(archive, entries[0].name,
                                  limit=_IMAGE_HEAD_BYTES)
        if image_dimensions(head):
            images = entries[:1]
    heads = _image_heads(archive, [e.name for e in images], password)
    result = []
    for entry in images:
        found = image_dimensions(heads.get(entry.name, b""))
        if found:
            fmt, width, height = found
            result.append(ArchiveImage(entry.name, entry.size,
                                       entry.compressed, fmt, width, height))
        else:
            result.append(ArchiveImage(entry.name, entry.size, entry.compressed))
    return result


@dataclass
class ArchiveImageExtract:
    """从包里提取一张图片的结果。"""

    name: str
    ok: bool
    output: Path | None = None
    error: str = ""


def extract_archive_image(archive: Path, name: str, output: Path,
                          password: str | None = None) -> Path:
    """把包内一张图片提取到 output（不解压整个包）。"""
    if Path(name).suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError(f"这不是图片文件：{name}")
    if archive.resolve() == output.resolve():
        raise ValueError("提取目标不能覆盖压缩包本身")
    data = read_archive_entry(archive, name, password=password)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    return output


def extract_archive_images(archive: Path, output_dir: Path,
                           password: str | None = None
                           ) -> list[ArchiveImageExtract]:
    """把包内图片全部提取到 output_dir（平铺，同名自动加 -2/-3）。

    单张失败（加密、损坏）只记录不中断其余；不覆盖已有文件。
    """
    images = list_archive_images(archive, password=password)
    output_dir.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    results: list[ArchiveImageExtract] = []
    for image in images:
        base = Path(image.name.replace("\\", "/")).name or "image"
        stem, suffix = Path(base).stem, Path(base).suffix
        candidate, number = base, 2
        while candidate.lower() in used or (output_dir / candidate).exists():
            candidate = f"{stem}-{number}{suffix}"
            number += 1
        used.add(candidate.lower())
        try:
            target = extract_archive_image(
                archive, image.name, output_dir / candidate, password=password)
            results.append(ArchiveImageExtract(image.name, True, target))
        except Exception as exc:  # noqa: BLE001 - 单张失败不中断批量提取
            results.append(ArchiveImageExtract(
                image.name, False, None, str(exc) or exc.__class__.__name__))
    return results


@dataclass
class ImageFileInfo:
    """一张本地图片文件的信息。"""

    path: Path
    format: str | None
    width: int | None
    height: int | None
    size: int
    mode: str = ""
    frames: int = 1

    def describe(self) -> str:
        dims = f"{self.width}x{self.height}" if self.width else "尺寸未知"
        extra = f"，{self.frames} 帧" if self.frames > 1 else ""
        mode = f"，模式 {self.mode}" if self.mode else ""
        return (f"{self.path.name}  {self.format or '未知格式'} {dims}"
                f"{mode}{extra}  {self.size} 字节")


def describe_image_file(path: Path) -> ImageFileInfo:
    """看一张本地图片的格式/尺寸/大小；装了 Pillow 还报模式与帧数。"""
    if not path.exists():
        raise FileNotFoundError(f"找不到文件：{path}")
    with path.open("rb") as fh:
        head = fh.read(_IMAGE_HEAD_BYTES)
    found = image_dimensions(head)
    fmt, width, height = found if found else (None, None, None)
    mode, frames = "", 1
    try:
        from PIL import Image
        with Image.open(path) as img:
            # 格式名与文件头识别保持一致（Pillow 写 WEBP，这里统一 WebP）
            fmt = fmt or {"WEBP": "WebP"}.get(img.format, img.format)
            width, height = img.size
            mode = img.mode
            frames = getattr(img, "n_frames", 1)
    except ImportError:
        pass  # 没 Pillow 就只用文件头识别
    except Exception as exc:  # noqa: BLE001 - Pillow 打不开说明不是完好图片
        if not found:
            raise ValueError(f"不是可识别的图片：{path}") from exc
    if not found and not fmt:
        raise ValueError(f"不是可识别的图片：{path}")
    return ImageFileInfo(path, fmt, width, height, path.stat().st_size,
                         mode, frames)


def _require_pillow():
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise MissingDependencyError(
            "图片转换/压缩需要安装 Pillow：pip install Pillow") from exc
    return Image, ImageOps


def _normalize_image_format(fmt: str) -> tuple[str, str]:
    key = fmt.lower().lstrip(".")
    if key not in IMAGE_OUTPUT_FORMATS:
        raise ValueError(
            "不支持的图片输出格式：" + fmt + "（支持 "
            + "/".join(sorted(set(IMAGE_OUTPUT_FORMATS))) + "）")
    return IMAGE_OUTPUT_FORMATS[key]


@dataclass
class ImageConvertResult:
    """单张图片转换/压缩的结果。"""

    source: Path
    ok: bool
    output: Path | None = None
    error: str = ""
    source_size: int = 0
    output_size: int = 0
    width: int = 0
    height: int = 0
    note: str = ""


def convert_image(source: Path, output: Path, quality: int = 85,
                  max_width: int | None = None, max_height: int | None = None,
                  scale: float | None = None) -> ImageConvertResult:
    """转换/压缩单张图片（jpg/png/webp/bmp/gif/tiff 互转）。

    quality 1-100 主要影响 jpg/webp；max_width/max_height 只缩小不放大；
    scale 是百分比（如 50 缩一半）。自动按 EXIF 方向摆正，输出不带
    EXIF/GPS 等元数据。动图只取第一帧并在 note 里说明。
    先写临时文件再改名，失败不留半截文件，也绝不覆盖原图。
    """
    if not source.exists():
        raise FileNotFoundError(f"找不到图片：{source}")
    if source.resolve() == output.resolve():
        raise ValueError("输出不能覆盖原图，请换一个输出路径")
    if not 1 <= quality <= 100:
        raise ValueError("quality 必须在 1-100 之间")
    for label, value in (("max_width", max_width), ("max_height", max_height)):
        if value is not None and value <= 0:
            raise ValueError(f"{label} 必须大于 0")
    if scale is not None and not 0 < scale <= 400:
        raise ValueError("scale 必须是 0-400 之间的百分比")
    pil_format, _ext = _normalize_image_format(output.suffix)
    Image, ImageOps = _require_pillow()
    output.parent.mkdir(parents=True, exist_ok=True)
    note = ""
    try:
        with Image.open(source) as opened:
            frames = getattr(opened, "n_frames", 1)
            if frames > 1:
                note = f"动图共 {frames} 帧，只转换了第一帧"
            img = ImageOps.exif_transpose(opened)
            img.load()
    except MissingDependencyError:
        raise
    except Exception as exc:  # noqa: BLE001 - 损坏/不是图片统一报错
        raise ValueError(f"打不开这张图片（可能已损坏）：{source}") from exc
    width, height = img.size
    if scale is not None:
        width = max(1, round(width * scale / 100))
        height = max(1, round(height * scale / 100))
    if max_width is not None or max_height is not None:
        ratio = min(1.0,
                    (max_width / width) if max_width else 1.0,
                    (max_height / height) if max_height else 1.0)
        width = max(1, round(width * ratio))
        height = max(1, round(height * ratio))
    if (width, height) != img.size:
        img = img.resize((width, height), Image.LANCZOS)
    if pil_format in ("JPEG", "BMP"):
        if img.mode in ("RGBA", "LA", "PA") or (
                img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")
    elif pil_format == "GIF" and img.mode not in ("P", "L"):
        img = img.convert("P", palette=Image.ADAPTIVE)
    save_kwargs: dict = {}
    if pil_format == "JPEG":
        save_kwargs = {"quality": quality, "optimize": True, "progressive": True}
    elif pil_format == "WEBP":
        save_kwargs = ({"lossless": True, "method": 4} if quality >= 100
                       else {"quality": quality, "method": 4})
    elif pil_format == "PNG":
        save_kwargs = {"optimize": True, "compress_level": 6}
    fd, tmp_name = tempfile.mkstemp(prefix="zip-tool-img-",
                                    dir=str(output.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        img.save(tmp, format=pil_format, **save_kwargs)
        os.replace(tmp, output)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return ImageConvertResult(
        source, True, output, "", source.stat().st_size,
        output.stat().st_size, width, height, note)


def batch_convert_images(inputs: list[Path], output_dir: Path,
                         fmt: str = "webp", quality: int = 85,
                         max_width: int | None = None,
                         max_height: int | None = None,
                         scale: float | None = None,
                         progress=None, cancel_event=None
                         ) -> list[ImageConvertResult]:
    """批量图片格式转换/压缩（学 HoneyView 批量转换+缩放）。

    inputs 可以是图片文件或文件夹（文件夹递归收集图片）。每张独立
    处理，单张失败不中断其余；同名/已有文件自动加 -2/-3，绝不
    覆盖原图或已有文件。没装 Pillow 时直接抛 MissingDependencyError
    并给出安装命令，不会生成一堆失败结果。
    """
    _pil_format, ext = _normalize_image_format(fmt)
    _require_pillow()  # 先确认依赖，缺了立刻明确提示
    if not inputs:
        raise ValueError("至少要给一张图片或一个文件夹")
    sources: list[Path] = []
    results: list[ImageConvertResult] = []
    for item in inputs:
        if item.is_dir():
            sources += [f for f in sorted(item.rglob("*"))
                        if f.is_file()
                        and f.suffix.lower() in IMAGE_EXTENSIONS]
        elif item.exists():
            sources.append(item)
        else:
            results.append(ImageConvertResult(
                item, False, None, f"找不到：{item}"))
    if not sources and not results:
        raise ValueError("没找到可转换的图片（文件夹里没有 jpg/png/webp/bmp 等图片）")
    output_dir.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    for index, source in enumerate(sources, 1):
        _check_cancel(cancel_event)
        candidate, number = source.stem + ext, 2
        while candidate.lower() in used or (output_dir / candidate).exists():
            candidate = f"{source.stem}-{number}{ext}"
            number += 1
        used.add(candidate.lower())
        try:
            results.append(convert_image(
                source, output_dir / candidate, quality=quality,
                max_width=max_width, max_height=max_height, scale=scale))
        except InterruptedError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单张失败不中断批量
            results.append(ImageConvertResult(
                source, False, None, str(exc) or exc.__class__.__name__,
                source.stat().st_size if source.exists() else 0))
        _report(progress, index, len(sources), source.name)
    return results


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




def convert_archive(source: Path, output: Path, password: str | None = None,
                    new_password: str | None = None, level: int = 9,
                    workers: int | None = None, progress=None,
                    cancel_event=None) -> Path:
    """格式转换：安全解到临时目录，再压缩成目标格式。"""
    if not source.exists():
        raise FileNotFoundError(f"找不到压缩包：{source}")
    if source.resolve() == output.resolve():
        raise ValueError("转换前后的文件不能是同一个")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="zip-tool-convert-") as tmp:
        content = Path(tmp) / "content"
        extract(source, content, password=password, cancel_event=cancel_event)
        items = sorted(content.iterdir())
        if not items:
            raise ValueError("源压缩包是空的，没法转换")
        if _single_format(output) and (len(items) != 1 or items[0].is_dir()):
            raise ValueError("目标是 gzip/bzip2/xz/zstd/brotli，只能装单个文件；源包里有多个文件，请转成 .zip/.tar.gz/.7z")
        staging = Path(tmp) / ("converted" + "".join(output.suffixes))
        compress(staging, items, level=level, password=new_password,
                 progress=progress, cancel_event=cancel_event, workers=workers)
        shutil.move(str(staging), str(output))
    return output


def _rewrite_zip(archive: Path, add_files, remove_names: set[str],
                 entry_comments: dict[str, str] | None = None) -> Path:
    """重写 zip 实现包内增删；同名条目以新文件为准。"""
    if not _is_zip(archive):
        raise ValueError("包内编辑目前只支持 .zip")
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    add_map = {str(arc).replace("\\", "/"): file for file, arc in add_files}
    removed = 0
    fd, tmp_name = tempfile.mkstemp(prefix="zip-tool-edit-", suffix=".zip",
                                    dir=str(archive.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with zipfile.ZipFile(archive) as src, \
                zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            dst.comment = src.comment  # 包注释别在包内编辑时丢掉
            for info in src.infolist():
                name = decode_zip_name(info)
                if name in remove_names:
                    removed += 1
                    continue
                if name in add_map:
                    continue  # 下面用新文件写入
                if info.flag_bits & 0x1:
                    raise ValueError("加密的 zip 不能直接编辑，请先解压重新压缩")
                # 保留条目注释/时间/权限：重写包内文件不该把笔记抹掉
                new_info = zipfile.ZipInfo(
                    name.rstrip("/") + "/" if info.is_dir() else name,
                    date_time=info.date_time)
                new_info.compress_type = zipfile.ZIP_DEFLATED
                new_info.external_attr = info.external_attr
                new_info.create_system = info.create_system
                if entry_comments is not None and name in entry_comments:
                    new_info.comment = _encode_comment(entry_comments[name])
                else:
                    new_info.comment = info.comment
                dst.writestr(new_info, b"" if info.is_dir() else src.read(info))
            for name, file in add_map.items():
                dst.write(file, arcname=name)
        if remove_names and removed == 0:
            raise ValueError("包里没有要删除的文件：" + "、".join(sorted(remove_names)))
        os.replace(tmp, archive)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return archive


def zip_add(archive: Path, inputs: list[Path]) -> Path:
    """往已有 zip 里加文件/文件夹（同名覆盖）。"""
    for item in inputs:
        if not item.exists():
            raise FileNotFoundError(f"找不到：{item}")
    return _rewrite_zip(archive, _collect_files(inputs), set())


def zip_remove(archive: Path, names: list[str]) -> Path:
    """从 zip 里删除指定条目。"""
    if not names:
        raise ValueError("至少要给一个要删除的包内文件名")
    return _rewrite_zip(archive, [], set(names))


@dataclass
class RepairResult:
    """zip 抢救结果：抢救/跳过数量与名单。"""

    output: Path
    rescued: int
    skipped: int
    names: list[str]
    skipped_names: list[str]


def _decode_local_name(raw: bytes, flags: int) -> str:
    """本地文件头里的条目名解码：UTF-8 标志优先，否则试 GBK（旧中文 zip）。"""
    if flags & 0x800:
        return raw.decode("utf-8", errors="replace")
    if all(byte < 0x80 for byte in raw):
        return raw.decode("ascii")
    try:
        decoded = raw.decode("gbk")
    except UnicodeDecodeError:
        return raw.decode("cp437", errors="replace")
    if any("\u4e00" <= ch <= "\u9fff" for ch in decoded):
        return decoded
    return raw.decode("cp437", errors="replace")


def _is_unsafe_entry_name(name: str) -> bool:
    """抢救时绝不放行的名字：绝对路径、盘符、.. 穿越（含反斜杠写法）。"""
    if not name or "\x00" in name:
        return True
    if name.startswith(("/", "\\")) or re.match(r"^[a-zA-Z]:", name):
        return True
    return ".." in re.split(r"[/\\]", name)


def _try_decompress_entry(method: int, data: bytes,
                          limit: int) -> tuple[bytes, int]:
    """解压一个 zip 条目的数据，返回 (内容, 实际消耗的压缩字节数)。

    只支持 stored/deflate/bzip2；其余方法（LZMA/PPMd/加密等）抛 ValueError，
    由调用方计为跳过。limit 是解压后大小上限，防抢救出压缩炸弹。
    """
    if method == zipfile.ZIP_STORED:
        if len(data) > limit:
            raise ValueError("条目过大")
        return data, len(data)
    if method == zipfile.ZIP_DEFLATED:
        decomp = zlib.decompressobj(-15)
    elif method == zipfile.ZIP_BZIP2:
        decomp = bz2.BZ2Decompressor()
    else:
        raise ValueError(f"不支持的压缩方法 {method}")
    content = decomp.decompress(data, limit + 1)
    if len(content) > limit:
        raise ValueError("条目解压后过大")
    if not decomp.eof:
        raise ValueError("条目数据不完整（被截断）")
    return content, len(data) - len(decomp.unused_data)


def repair_zip(source: Path, output: Path) -> RepairResult:
    """抢救中央目录损坏/截断的 zip：扫描本地文件头，逐个验证后重写新 zip。

    学 Bandizip Pro 的压缩包修复：不依赖中央目录，只认本地文件头；
    每个条目都要通过解压 + CRC + 大小校验才抢救，损坏/加密/路径穿越/
    重复条目跳过并计数，绝不崩溃、绝不把穿越条目写进新包。
    限制：整包读入内存；只抢救 stored/deflate/bzip2 条目；
    本地头本身损坏的条目无法抢救。没有可抢救条目时仍写出合法空 zip。
    """
    if not source.exists():
        raise FileNotFoundError(f"找不到压缩包：{source}")
    if source.resolve() == output.resolve():
        raise ValueError("抢救输出不能覆盖源文件，请换一个输出路径")
    data = source.read_bytes()
    rescued_entries: list[tuple[str, bytes]] = []
    skipped_names: list[str] = []
    seen: set[str] = set()
    total_rescued = 0
    pos = 0
    while True:
        idx = data.find(b"PK\x03\x04", pos)
        if idx < 0:
            break
        if idx + 30 > len(data):
            skipped_names.append(f"偏移 {idx} 处的残缺条目")
            break
        (_sig, _ver, flags, method, _time, _date, crc, csize, usize,
         name_len, extra_len) = struct.unpack_from("<IHHHHHIIIHH", data, idx)
        name_start = idx + 30
        data_start = name_start + name_len + extra_len
        if data_start > len(data):
            skipped_names.append(f"偏移 {idx} 处的残缺条目")
            pos = idx + 4
            continue
        name = _decode_local_name(data[name_start:name_start + name_len], flags)
        # ZIP64 扩展字段：大小为 0xFFFFFFFF 时真值在 extra 里（先 usize 后 csize）
        extra = data[name_start + name_len:data_start]
        offset = 0
        while offset + 4 <= len(extra):
            tag, size = struct.unpack_from("<HH", extra, offset)
            body = extra[offset + 4:offset + 4 + size]
            if tag == 0x0001:
                cursor = 0
                if usize == 0xFFFFFFFF and cursor + 8 <= len(body):
                    usize = struct.unpack_from("<Q", body, cursor)[0]
                    cursor += 8
                if csize == 0xFFFFFFFF and cursor + 8 <= len(body):
                    csize = struct.unpack_from("<Q", body, cursor)[0]
            offset += 4 + size
        has_descriptor = bool(flags & 0x08)  # 数据描述符：本地头大小可能为 0
        size_known = csize > 0 or not has_descriptor
        # 结构完整时失败也跳过整个条目，避免把压缩数据里的 PK 误认成新条目
        jump = data_start + csize if size_known and data_start + csize <= len(data) else idx + 4
        try:
            if flags & 0x1:
                raise ValueError("加密条目无法抢救")
            if _is_unsafe_entry_name(name):
                raise ValueError("路径穿越条目拒绝抢救")
            clean = name.replace("\\", "/")
            if clean.lower() in seen:
                raise ValueError("重复条目")
            if clean.endswith("/"):
                content, next_pos = b"", data_start + (csize if size_known else 0)
            elif size_known:
                if data_start + csize > len(data):
                    raise ValueError("条目数据被截断")
                content, consumed = _try_decompress_entry(
                    method, data[data_start:data_start + csize],
                    min(usize, MAX_EXTRACT_BYTES) if usize else MAX_EXTRACT_BYTES)
                if consumed != csize:
                    raise ValueError("条目压缩数据长度对不上")
                next_pos = data_start + csize
                if has_descriptor:  # 跳过数据描述符（带/不带签名）
                    if data[next_pos:next_pos + 4] == b"PK\x07\x08":
                        next_pos += 16
                    elif next_pos + 12 <= len(data) and struct.unpack_from(
                            "<III", data, next_pos) == (crc, csize, usize):
                        next_pos += 12
            else:
                # 流式写入的 zip：本地头没写大小，靠解压器自己判断数据在哪结束
                if method == zipfile.ZIP_STORED:
                    raise ValueError("无大小信息的 stored 条目无法确定边界")
                content, consumed = _try_decompress_entry(
                    method, data[data_start:], MAX_EXTRACT_BYTES)
                next_pos = data_start + consumed
                desc = next_pos + 4 if data[next_pos:next_pos + 4] == b"PK\x07\x08" else next_pos
                if desc + 12 <= len(data):
                    desc_crc, _desc_csize, _desc_usize = struct.unpack_from(
                        "<III", data, desc)
                    if desc_crc:
                        crc = desc_crc
                    next_pos = desc + 12
            if usize and len(content) != usize:
                raise ValueError("条目大小对不上")
            if crc and zlib.crc32(content) != crc:
                raise ValueError("条目 CRC 校验失败")
            if total_rescued + len(content) > MAX_EXTRACT_BYTES:
                raise ValueError("抢救总量超过安全上限")
            seen.add(clean.lower())
            rescued_entries.append((clean, content))
            total_rescued += len(content)
            pos = next_pos
        except Exception:  # noqa: BLE001 - 单个条目损坏只跳过，不中断抢救
            skipped_names.append(name or f"偏移 {idx} 处的条目")
            pos = jump
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in rescued_entries:
            zf.writestr(name, content)
    names = [name for name, _ in rescued_entries]
    return RepairResult(output, len(names), len(skipped_names),
                        names, skipped_names)


@dataclass
class BatchResult:
    """批量解压中单个包的结果。"""

    archive: Path
    ok: bool
    output_dir: Path | None = None
    error: str = ""


def batch_extract(archives: list[Path], output_dir: Path,
                  password: str | None = None, progress=None,
                  cancel_event=None) -> list[BatchResult]:
    """批量智能解压（学 PeaZip）：每个包解到 output_dir 下各自的子目录。

    子目录名取包名去后缀；同名冲突自动加 -2/-3。单个包失败（损坏、
    不存在、安全检查不过）只记录不中断，其余继续解。
    """
    if not archives:
        raise ValueError("至少要给一个压缩包")
    output_dir.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    results: list[BatchResult] = []
    for archive in archives:
        _check_cancel(cancel_event)
        stem = _archive_stem(archive)
        candidate, number = stem, 2
        while candidate.lower() in used or (
                (output_dir / candidate).exists()
                and not ((output_dir / candidate).is_dir()
                         and not any((output_dir / candidate).iterdir()))):
            candidate = f"{stem}-{number}"
            number += 1
        used.add(candidate.lower())
        target = output_dir / candidate
        try:
            entries = [e.name.replace("\\", "/").strip("/")
                       for e in inspect_archive(archive)]
            tops = {name.split("/")[0] for name in entries if name}
            if tops == {candidate} and any("/" in e for e in entries):
                # 包内只有一个与子目录同名的顶层文件夹：直接解，不套娃
                # （单文件包如 .br 内层是文件不是文件夹，不能走这条）
                extract(archive, output_dir, password=password,
                        progress=progress, cancel_event=cancel_event)
            else:
                extract(archive, target, password=password,
                        progress=progress, cancel_event=cancel_event)
            results.append(BatchResult(archive, True, target))
        except InterruptedError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单包失败不中断批量
            results.append(BatchResult(
                archive, False, None, str(exc) or exc.__class__.__name__))
    return results


# ---------------------------------------------------------------- v5.3
# 学 7-Zip/PeaZip/NanaZip 的文件管理器式浏览、WinRAR 的剪贴板粘贴文件、
# Bandizip/PeaZip/WinRAR 的压缩包注释、Bandizip Pro/PeaZip 的压缩密码
# 管理。截图录屏、桌面宠物与压缩无关，不硬塞（见 README v5.3 说明）。

ARCHIVE_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip",
                    ".tar", ".7z", ".gz", ".bz2", ".xz", ".zst", ".zstd",
                    ".br", ".rar", ".iso")
ZIP_COMMENT_LIMIT = 65535  # ZIP 注释字段是 16 位长度，超了必须报错不能截断


def is_archive_path(path: Path) -> bool:
    """按后缀判断是不是本工具认得的压缩包（文件管理器里标记/双击打开用）。"""
    return path.name.lower().endswith(ARCHIVE_SUFFIXES)


def format_size(size: int | None) -> str:
    """人话文件大小：123 B / 4.5 KB / 2.0 MB。"""
    if size is None:
        return "-"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


@dataclass
class FileEntry:
    """文件管理器里的一行：本地文件或文件夹。"""

    name: str
    path: Path
    is_dir: bool
    size: int | None = None       # 文件夹为 None（不递归统计，免得卡）
    modified: float = 0.0
    is_archive: bool = False
    is_link: bool = False

    def describe(self) -> str:
        icon = "📁" if self.is_dir else ("🗜️" if self.is_archive else "📄")
        stamp = (time.strftime("%Y-%m-%d %H:%M", time.localtime(self.modified))
                 if self.modified else "-")
        return f"{icon} {self.name}  {format_size(self.size)}  {stamp}"


def browse_directory(directory: Path, show_hidden: bool = False,
                     filter_text: str = "", sort: str = "name"
                     ) -> list[FileEntry]:
    """文件管理器式浏览一个目录（学 7-Zip/PeaZip 双栏、即时过滤）。

    文件夹排前面；sort 可选 name/size/time。filter_text 是名字子串过滤
    （不分大小写）。读不到属性的条目不崩溃，大小/时间显示未知。
    """
    if not directory.exists():
        raise FileNotFoundError(f"找不到目录：{directory}")
    if not directory.is_dir():
        raise ValueError(f"这不是目录：{directory}（看压缩包内容请用 list/info）")
    if sort not in ("name", "size", "time"):
        raise ValueError("sort 只能是 name、size 或 time")
    entries: list[FileEntry] = []
    for child in directory.iterdir():
        if not show_hidden and child.name.startswith("."):
            continue
        if filter_text and filter_text.lower() not in child.name.lower():
            continue
        try:
            stat_result = child.stat()
            modified = stat_result.st_mtime
            is_dir = child.is_dir()
            size = None if is_dir else stat_result.st_size
        except OSError:
            is_dir, size, modified = False, None, 0.0
        entries.append(FileEntry(
            child.name, child, is_dir, size, modified,
            is_archive_path(child) and not is_dir, child.is_symlink()))
    if sort == "size":
        entries.sort(key=lambda e: (not e.is_dir, -(e.size or 0),
                                    e.name.lower()))
    elif sort == "time":
        entries.sort(key=lambda e: (not e.is_dir, -e.modified,
                                    e.name.lower()))
    else:
        entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
    return entries


def extract_selected(archive: Path, names: list[str], output_dir: Path,
                     password: str | None = None, progress=None,
                     cancel_event=None) -> list[Path]:
    """只解压包里选中的条目（学 Bandizip 选中解压、7-Zip 双栏复制）。

    选中文件夹条目会连同其下所有文件一起解。路径穿越/链接条目一律
    拒绝；名字不存在明确报错。zip/tar 流式写盘，其余格式经
    read_archive_entry 读取（大条目会进内存，已在 README 注明）。
    """
    if not names:
        raise ValueError("至少要选一个要解压的包内条目")
    entries = inspect_archive(archive)
    by_name = {e.name.replace("\\", "/").strip("/"): e for e in entries}
    wanted: dict[str, ArchiveEntry] = {}
    for raw in names:
        clean = raw.replace("\\", "/").strip("/")
        if clean in by_name:
            wanted[clean] = by_name[clean]
            if by_name[clean].is_dir:  # 选文件夹 = 选它下面全部
                for key, entry in by_name.items():
                    if key.startswith(clean + "/"):
                        wanted[key] = entry
        else:  # 也允许直接给文件夹前缀（包里可能没有目录条目）
            children = {k: v for k, v in by_name.items()
                        if k.startswith(clean + "/")}
            if not children:
                raise ValueError(f"包里没有这个条目：{raw}")
            wanted.update(children)
    selected = [wanted[k] for k in sorted(wanted)]
    for entry in selected:
        if entry.is_link:
            raise ValueError(f"不安全的链接，已拒绝解压：{entry.name}")
        _safe_target(output_dir, entry.name)
    if sum(e.size for e in selected) > MAX_EXTRACT_BYTES:
        raise ValueError("选中条目解压后总大小超过安全上限，已拒绝")
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    files = [e for e in selected if not e.is_dir]
    for entry in selected:
        if entry.is_dir:
            _safe_target(output_dir, entry.name).mkdir(
                parents=True, exist_ok=True)
    if _is_zip(archive):
        with _zip_opener()(archive) as zf:
            infos = {decode_zip_name(i).replace("\\", "/").strip("/"): i
                     for i in zf.infolist()}
            for index, entry in enumerate(files, 1):
                _check_cancel(cancel_event)
                key = entry.name.replace("\\", "/").strip("/")
                target = _safe_target(output_dir, entry.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(infos[key],
                             pwd=password.encode() if password else None
                             ) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                written.append(target)
                _report(progress, index, len(files), entry.name)
    elif _is_tar(archive):
        with tarfile.open(archive) as tf:
            members = {m.name.strip("/").removeprefix("./"): m
                       for m in tf.getmembers()}
            for index, entry in enumerate(files, 1):
                _check_cancel(cancel_event)
                key = entry.name.replace("\\", "/").strip("/")
                member = members.get(key)
                handle = tf.extractfile(member) if member else None
                if handle is None:
                    raise ValueError(f"包里没有这个文件：{entry.name}")
                target = _safe_target(output_dir, entry.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with handle, target.open("wb") as dst:
                    shutil.copyfileobj(handle, dst, 1024 * 1024)
                written.append(target)
                _report(progress, index, len(files), entry.name)
    else:
        for index, entry in enumerate(files, 1):
            _check_cancel(cancel_event)
            target = _safe_target(output_dir, entry.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(read_archive_entry(
                archive, entry.name, password=password))
            written.append(target)
            _report(progress, index, len(files), entry.name)
    return written


# ---------------- v5.4：哈希/校验清单/重复文件/包内搜索/分别压缩 ----------------
# 学 NanaZip 多哈希、PeaZip 重复文件查找与包内搜索、好压包内文件查找；
# 校验清单用 GNU coreutils 兼容格式（sha256sum -c 能直接验）。

HASH_ALGORITHMS = ("md5", "sha1", "sha256", "sha512", "blake2b", "crc32")
_HASH_DIGEST_LENGTHS = {32: "md5", 40: "sha1", 64: "sha256",
                        128: "sha512", 8: "crc32"}


def _normalize_hash_algorithm(algorithm: str) -> str:
    algo = algorithm.lower().replace("-", "").replace("_", "")
    aliases = {"sha2256": "sha256", "blake2": "blake2b"}
    algo = aliases.get(algo, algo)
    if algo not in HASH_ALGORITHMS:
        raise ValueError(
            f"不支持的哈希算法：{algorithm}"
            f"（可选：{'、'.join(HASH_ALGORITHMS)}）")
    return algo


def hash_file(path: Path, algorithm: str = "sha256") -> str:
    """计算文件哈希（学 NanaZip 多哈希）：md5/sha1/sha256/sha512/
    blake2b/crc32，流式读取，大文件不进内存。"""
    if not path.exists():
        raise FileNotFoundError(f"找不到文件：{path}")
    if path.is_dir():
        raise ValueError(f"这是目录，不能算哈希：{path}（请给具体文件）")
    algo = _normalize_hash_algorithm(algorithm)
    if algo == "crc32":
        crc = 0
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                crc = zlib.crc32(chunk, crc)
        return f"{crc & 0xFFFFFFFF:08x}"
    digest = hashlib.new(algo)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iter_input_files(inputs: list[Path]) -> list[Path]:
    """展开文件/目录输入为文件列表：目录递归、跳过符号链接、防重复。"""
    files: list[Path] = []
    seen: set[str] = set()
    for item in inputs:
        if not item.exists():
            raise FileNotFoundError(f"找不到：{item}")
        candidates = (sorted(p for p in item.rglob("*")
                             if p.is_file() and not p.is_symlink())
                      if item.is_dir() else [item])
        for candidate in candidates:
            key = str(candidate.resolve())
            if key not in seen:
                seen.add(key)
                files.append(candidate)
    return files


@dataclass
class DuplicateGroup:
    """一组内容完全相同的文件。"""

    size: int
    digest: str
    algorithm: str
    paths: list[Path]

    @property
    def wasted_bytes(self) -> int:
        """只留一份能省下的空间。"""
        return self.size * (len(self.paths) - 1)

    def describe(self) -> str:
        lines = [f"{len(self.paths)} 份相同内容，每份 {format_size(self.size)}"
                 f"，可省 {format_size(self.wasted_bytes)}"
                 f"（{self.algorithm} {self.digest[:16]}…）"]
        lines += [f"  {path}" for path in self.paths]
        return "\n".join(lines)


def find_duplicates(inputs: list[Path], min_size: int = 1,
                    algorithm: str = "sha256", progress=None,
                    cancel_event=None) -> list[DuplicateGroup]:
    """查找重复文件（学 PeaZip duplicate finder）。

    先按大小分组、只对同大小文件算哈希（快）；符号链接跳过（防循环
    与误报）；同一物理文件（硬链接/重复传入）只算一份，不算重复。
    只报告、绝不自动删除——删哪份由主人决定。结果按可省空间降序。
    """
    if min_size < 0:
        raise ValueError("min_size 不能为负数")
    algo = _normalize_hash_algorithm(algorithm)
    by_size: dict[int, list[Path]] = {}
    seen_inodes: set[tuple[int, int]] = set()
    for path in _iter_input_files(inputs):
        _check_cancel(cancel_event)
        try:
            stat_result = path.stat()
        except OSError:
            continue
        inode_key = (stat_result.st_dev, stat_result.st_ino)
        if inode_key in seen_inodes:
            continue
        seen_inodes.add(inode_key)
        if stat_result.st_size >= min_size:
            by_size.setdefault(stat_result.st_size, []).append(path)
    groups: list[DuplicateGroup] = []
    candidates = [p for paths in by_size.values() if len(paths) > 1
                  for p in paths]
    by_digest: dict[tuple[int, str], list[Path]] = {}
    for index, path in enumerate(candidates, 1):
        _check_cancel(cancel_event)
        try:
            digest = hash_file(path, algo)
        except OSError:
            continue  # 读不了的文件跳过，不中断整场查找
        by_digest.setdefault((path.stat().st_size, digest), []).append(path)
        _report(progress, index, len(candidates), str(path))
    for (size, digest), paths in by_digest.items():
        if len(paths) > 1:
            groups.append(DuplicateGroup(
                size, digest, algo, sorted(paths, key=str)))
    groups.sort(key=lambda g: (-g.wasted_bytes, str(g.paths[0])))
    return groups


@dataclass
class ChecksumEntry:
    """校验清单里的一行 / 一次校验结果。"""

    path: Path
    digest: str
    status: str = "ok"          # ok / missing / mismatch / error
    actual: str = ""

    def describe(self) -> str:
        if self.status == "ok":
            return f"✅ {self.path}"
        if self.status == "missing":
            return f"❌ {self.path}（文件不存在）"
        if self.status == "mismatch":
            return (f"❌ {self.path}（内容已变化：清单 {self.digest[:16]}…"
                    f" ≠ 实际 {self.actual[:16]}…）")
        return f"❌ {self.path}（{self.actual or '读取失败'}）"


def _escape_manifest_name(name: str) -> str:
    # GNU coreutils 规则：含反斜杠/换行的文件名整行加 \ 前缀并转义
    if "\\" in name or "\n" in name:
        return "\\" + name.replace("\\", "\\\\").replace("\n", "\\n")
    return name


def _unescape_manifest_name(name: str) -> str:
    if name.startswith("\\"):
        return name[1:].replace("\\n", "\n").replace("\\\\", "\\")
    return name


def create_checksum_manifest(output: Path, inputs: list[Path],
                             algorithm: str = "sha256") -> list[ChecksumEntry]:
    """生成校验清单（学 NanaZip/PeaZip 哈希工具 + coreutils 格式）。

    每行 `哈希 *相对路径`，相对清单所在目录，`sha256sum -c` 可直接
    验证。目录递归展开；清单文件本身不会被算进去；没有文件时报错
    不写空清单。
    """
    algo = _normalize_hash_algorithm(algorithm)
    if algo == "crc32":
        raise ValueError("crc32 太弱，不适合做校验清单，请用 sha256 等算法")
    files = _iter_input_files(inputs)
    output_resolved = output.resolve()
    files = [f for f in files if f.resolve() != output_resolved]
    if not files:
        raise ValueError("没有可校验的文件（输入是空目录？）")
    output.parent.mkdir(parents=True, exist_ok=True)
    base = output.parent.resolve()
    entries: list[ChecksumEntry] = []
    lines: list[str] = []
    for path in files:
        digest = hash_file(path, algo)
        try:
            shown = str(path.resolve().relative_to(base))
        except ValueError:
            shown = str(path.resolve())  # 不在清单目录下就写绝对路径
        shown = shown.replace(os.sep, "/")
        lines.append(f"{digest} *{_escape_manifest_name(shown)}")
        entries.append(ChecksumEntry(Path(shown), digest))
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return entries


def verify_checksum_manifest(manifest: Path,
                             algorithm: str | None = None
                             ) -> list[ChecksumEntry]:
    """验证校验清单：逐个文件重算哈希比对。

    算法可由 --algorithm 指定，否则按清单后缀（.sha256 等）或哈希
    长度推断。文件不存在/内容变化逐个报告，不中断其余校验。
    """
    if not manifest.exists():
        raise FileNotFoundError(f"找不到校验清单：{manifest}")
    algo = (_normalize_hash_algorithm(algorithm) if algorithm else None)
    if algo is None:
        suffix = manifest.suffix.lower().lstrip(".")
        if suffix in HASH_ALGORITHMS:
            algo = suffix
    results: list[ChecksumEntry] = []
    for raw_line in manifest.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^(\\?[0-9a-fA-F]+)\s+\*?(.*)$", line)
        if not match:
            results.append(ChecksumEntry(Path(line), "", "error",
                                         "清单行格式不对"))
            continue
        digest, name = match.group(1).lower(), match.group(2).strip()
        line_algo = algo or _HASH_DIGEST_LENGTHS.get(len(digest))
        if line_algo is None:
            results.append(ChecksumEntry(
                Path(name), digest, "error",
                "推断不出哈希算法，请用 --algorithm 指定"))
            continue
        shown = _unescape_manifest_name(name)
        target = Path(shown)
        if not target.is_absolute():
            target = manifest.parent / target
        if not target.is_file():
            results.append(ChecksumEntry(Path(shown), digest, "missing"))
            continue
        try:
            actual = hash_file(target, line_algo)
        except OSError as exc:
            results.append(ChecksumEntry(Path(shown), digest, "error",
                                         str(exc)))
            continue
        status = "ok" if actual.lower() == digest else "mismatch"
        results.append(ChecksumEntry(Path(shown), digest, status, actual))
    if not results:
        raise ValueError("校验清单是空的（没有可验证的行）")
    return results


@dataclass
class ArchiveSearchHit:
    """包内搜索的一个命中。"""

    name: str
    size: int
    matched_in: str             # name / content / name+content
    snippet: str = ""

    def describe(self) -> str:
        where = {"name": "文件名", "content": "内容",
                 "name+content": "文件名+内容"}[self.matched_in]
        text = f"{self.name}  ({format_size(self.size)}，命中{where})"
        if self.snippet:
            text += f"\n    …{self.snippet}…"
        return text


@dataclass
class ArchiveSearchResult:
    hits: list[ArchiveSearchHit]
    scanned: int = 0            # 实际搜了内容的条目数
    skipped_large: int = 0      # 超过内容搜索上限跳过的
    skipped_binary: int = 0     # 二进制内容跳过的
    unreadable: int = 0         # 加密/损坏读不了的


def search_archive(archive: Path, query: str, regex: bool = False,
                   content: bool = False, case_sensitive: bool = False,
                   password: str | None = None,
                   max_content_bytes: int = 2 * 1024**2
                   ) -> ArchiveSearchResult:
    """包内搜索（学 PeaZip search in archives、好压包内文件查找）。

    默认搜文件名；content=True 连文本内容一起搜（单条目上限
    max_content_bytes，二进制/超大/读不了的跳过并计数报告，不崩溃）。
    regex=True 时 query 是正则表达式。链接条目不读内容（防逃逸）。
    """
    if not query:
        raise ValueError("搜索关键词不能为空")
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        pattern = re.compile(query if regex else re.escape(query), flags)
    except re.error as exc:
        raise ValueError(f"正则表达式写错了：{exc}") from exc
    result = ArchiveSearchResult(hits=[])
    for entry in inspect_archive(archive):
        if entry.is_dir:
            continue
        name_hit = bool(pattern.search(entry.name))
        snippet = ""
        content_hit = False
        if content and not entry.is_link:
            if entry.size > max_content_bytes:
                result.skipped_large += 1
            else:
                try:
                    data = read_archive_entry(
                        archive, entry.name, password=password,
                        limit=max_content_bytes + 1)
                except Exception:  # noqa: BLE001 - 加密/损坏条目计数跳过
                    result.unreadable += 1
                    data = b""
                if data:
                    if b"\x00" in data[:8192]:
                        result.skipped_binary += 1
                    else:
                        result.scanned += 1
                        text = data.decode("utf-8", errors="replace")
                        match = pattern.search(text)
                        if match:
                            content_hit = True
                            start = max(0, match.start() - 40)
                            snippet = " ".join(
                                text[start:match.end() + 40].split())
        if name_hit or content_hit:
            matched = ("name+content" if name_hit and content_hit
                       else "name" if name_hit else "content")
            result.hits.append(ArchiveSearchHit(
                entry.name, entry.size, matched, snippet))
    return result


@dataclass
class SeparateResult:
    """分别压缩中一个输入的结果（单个失败不中断其余）。"""

    source: Path
    output: Path | None
    ok: bool
    error: str = ""


def compress_separate(output_dir: Path, inputs: list[Path],
                      fmt: str = "zip", level: int = 9,
                      password: str | None = None,
                      exclude: list[str] | None = None,
                      clean_junk: bool = False, progress=None,
                      cancel_event=None) -> list[SeparateResult]:
    """分别压缩（学 PeaZip add to separate archives）：每个文件/文件夹
    各压一个包（照片1.jpg.zip、文件夹.zip），重名自动加 -2/-3，
    单个失败不中断其余，失败不留半截包。"""
    normalized = fmt.lower().lstrip(".")
    if normalized not in ("zip", "7z", "tar", "tar.gz", "tgz",
                          "tar.bz2", "tar.xz"):
        raise ValueError(
            f"分别压缩只支持 zip/7z/tar/tar.gz 等打包格式，不支持：{fmt}")
    if not inputs:
        raise ValueError("至少要给一个要压缩的文件或文件夹")
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[SeparateResult] = []
    used_names: set[str] = set()
    for index, item in enumerate(inputs, 1):
        _check_cancel(cancel_event)
        base_name = f"{item.name}.{normalized}"
        candidate, counter = base_name, 2
        while candidate.lower() in used_names or \
                (output_dir / candidate).exists():
            stem = item.name
            candidate = f"{stem}-{counter}.{normalized}"
            counter += 1
        used_names.add(candidate.lower())
        output = output_dir / candidate
        try:
            compress(output, [item], level=level, password=password,
                     exclude=exclude, clean_junk=clean_junk,
                     cancel_event=cancel_event)
            results.append(SeparateResult(item, output, True))
        except Exception as exc:  # noqa: BLE001 - 单个失败汇总报告
            output.unlink(missing_ok=True)
            results.append(SeparateResult(
                item, None, False, str(exc) or exc.__class__.__name__))
        _report(progress, index, len(inputs), item.name)
    return results


# ---------------- 剪贴板文件列表（粘贴压缩） ----------------

def parse_clipboard_file_list(text: str) -> list[Path]:
    """把剪贴板里的文件列表解析成路径（学 WinRAR 粘贴文件进压缩包）。

    认这些形态：每行一个路径、带引号的路径、file:// URI 列表
    （Linux/macOS 文件管理器复制文件时就是 text/uri-list）、GNOME 的
    x-special/gnome-copied-files（首行 copy/cut）、JSON 字符串数组。
    去重保序；不存在的路径也保留，由调用方报告跳过，不在这里丢。
    """
    if not text or not text.strip():
        return []
    stripped = text.strip()
    lines: list[str] = []
    if stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                lines = [str(item) for item in parsed]
        except (ValueError, TypeError):
            lines = []
    if not lines:
        lines = stripped.splitlines()
    paths: list[Path] = []
    seen: set[str] = set()
    for raw_line in lines:
        line = raw_line.strip().strip("\x00")
        if not line or line.startswith("#"):
            continue
        if line.lower() in ("copy", "cut"):  # GNOME 复制文件头
            continue
        if len(line) >= 2 and line[0] == line[-1] and line[0] in "\"'":
            line = line[1:-1].strip()
        if line.lower().startswith("file:"):
            # Windows 形态五花八门：file:///C:/x、file://C:/x、
            # file://C:\x（str(Path) 拼出来的就是这种，urlparse 会把
            # C:\Users\... 当 netloc 解析出 //C:/... 假重复项）、
            # file://localhost/C:/x、file://server/share/x（UNC）。
            rest = line[5:].replace("\\", "/")
            drive = re.match(r"^/{0,3}([a-zA-Z]:/.*)$", rest)
            if drive:
                line = unquote(drive.group(1))
            elif rest.lower().startswith("//localhost/"):
                line = unquote(rest[len("//localhost"):])
                if re.match(r"^/[a-zA-Z]:", line):
                    line = line[1:]
            else:
                parsed = urlparse("file:" + rest)
                decoded = unquote(parsed.path)
                if parsed.netloc and parsed.netloc not in ("", "localhost"):
                    decoded = f"//{parsed.netloc}{decoded}"
                if re.match(r"^/[a-zA-Z]:", decoded):  # file:///C:/...
                    decoded = decoded[1:]
                line = decoded
        if not line:
            continue
        if re.match(r"^[a-zA-Z]:[\\/]", line) or line.startswith("\\\\"):
            line = line.replace("\\", "/")  # Windows 路径统一斜杠，跨平台一致
        path = Path(line).expanduser()
        norm = str(path).replace("\\", "/")
        # Windows 盘符/UNC 路径大小写不敏感，混合斜杠与重复斜杠视为同一路径去重
        if re.match(r"^[a-zA-Z]:", norm) or norm.startswith("//"):
            unc = norm.startswith("//")
            norm = re.sub(r"/{2,}", "/", norm).lower()
            key = ("//" + norm.lstrip("/")) if unc else norm
        else:
            key = norm
        if key not in seen:
            seen.add(key)
            paths.append(path)
    return paths


def _clipboard_text_via_command() -> str:
    """Linux/macOS 用系统工具读剪贴板文本/URI 列表；都没有就明确报错。"""
    if sys.platform == "darwin":
        commands = [["pbpaste"]]
    elif sys.platform.startswith("linux"):
        commands = [
            ["wl-paste", "--type", "text/uri-list"],
            ["wl-paste", "--no-newline"],
            ["xclip", "-selection", "clipboard", "-t", "text/uri-list", "-o"],
            ["xclip", "-selection", "clipboard", "-o"],
            ["xsel", "--clipboard", "--output"],
        ]
    else:
        commands = []
    for command in commands:
        if shutil.which(command[0]) is None:
            continue
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    raise ValueError(
        "读不到剪贴板文件列表：请先在文件管理器里复制文件，"
        "或用 --list-file 文件 / --stdin 传入路径列表"
        "（Linux 需要 wl-paste、xclip 或 xsel 之一）")


def _clipboard_files_windows() -> list[Path]:
    """Windows 读 CF_HDROP：资源管理器复制文件时剪贴板里就是它。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32   # type: ignore[attr-defined]
    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    cf_hdrop = 15
    if not user32.OpenClipboard(None):
        raise ValueError("打不开剪贴板，请稍后再试")
    try:
        handle = user32.GetClipboardData(cf_hdrop)
        if not handle:
            return []
        count = shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
        paths = []
        for index in range(count):
            length = shell32.DragQueryFileW(handle, index, None, 0)
            buffer = ctypes.create_unicode_buffer(length + 1)
            shell32.DragQueryFileW(handle, index, buffer, length + 1)
            paths.append(Path(buffer.value))
        return paths
    finally:
        user32.CloseClipboard()


def read_clipboard_file_paths() -> list[Path]:
    """读系统剪贴板里的文件列表。

    Windows 读 CF_HDROP（资源管理器复制文件）；Linux 读
    text/uri-list（wl-paste/xclip/xsel）；macOS 读 pbpaste 文本。
    剪贴板里不是文件列表时返回空列表或明确报错，不瞎猜。
    """
    if sys.platform == "win32":
        paths = _clipboard_files_windows()
        if paths:
            return paths
    return parse_clipboard_file_list(_clipboard_text_via_command())


@dataclass
class ClipboardCompressResult:
    """剪贴板粘贴压缩的结果：用了哪些、跳过了哪些不存在的。"""

    output: Path
    used: list[Path]
    missing: list[Path]


def compress_clipboard_files(output: Path, paths: list[Path] | None = None,
                             level: int = 9, password: str | None = None,
                             comment: str | None = None, progress=None,
                             cancel_event=None, exclude: list[str] | None = None,
                             clean_junk: bool = False) -> ClipboardCompressResult:
    """把剪贴板文件列表压缩（paths 不给就读系统剪贴板）。

    不存在的路径跳过并报告；一个存在的都没有时明确报错、不留空包。
    """
    if paths is None:
        paths = read_clipboard_file_paths()
    used = [p for p in paths if p.exists()]
    missing = [p for p in paths if not p.exists()]
    if not used:
        raise ValueError(
            "剪贴板里没有可压缩的文件：请先在文件管理器里复制文件再粘贴压缩"
            + (f"（解析到 {len(missing)} 个不存在的路径）" if missing else ""))
    result = compress(output, used, level=level, password=password,
                      comment=comment, progress=progress,
                      cancel_event=cancel_event, exclude=exclude,
                      clean_junk=clean_junk)
    return ClipboardCompressResult(result, used, missing)


# ---------------- 压缩包注释 / 笔记 ----------------

def _encode_comment(text: str) -> bytes:
    encoded = text.encode("utf-8")
    if len(encoded) > ZIP_COMMENT_LIMIT:
        raise ValueError(
            f"注释太长：{len(encoded)} 字节，ZIP 注释上限 "
            f"{ZIP_COMMENT_LIMIT} 字节（约 {ZIP_COMMENT_LIMIT // 3} 个汉字），"
            "请精简后再保存（不会偷偷截断）")
    return encoded


def _decode_comment(raw: bytes) -> str:
    if not raw:
        return ""
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp437", errors="replace")


def get_archive_comment(archive: Path) -> str:
    """读压缩包注释/笔记。zip 读标准注释字段；rar 尽力读（需 rarfile）。

    其他格式没有标准注释字段，明确报错而不是假装为空。
    """
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if _is_zip(archive):
        with zipfile.ZipFile(archive) as zf:
            return _decode_comment(zf.comment)
    if _is_rar(archive):
        rarfile = _require("rarfile", "rarfile", note="（还需要系统装 unrar）")
        with rarfile.RarFile(archive) as rf:
            comment = getattr(rf, "comment", None) or b""
            if isinstance(comment, str):
                return comment
            return _decode_comment(comment)
    raise ValueError("这个格式没有标准注释字段：注释/笔记目前支持 .zip（读也支持 .rar）")


def set_archive_comment(archive: Path, text: str) -> str:
    """写/改 zip 压缩包注释（空字符串 = 清除）。返回写入的注释。

    只改中央目录末尾的注释，不重压包内文件；超长明确报错不截断。
    """
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if not _is_zip(archive):
        raise ValueError("写压缩包注释目前只支持 .zip（其他格式没有标准注释字段）")
    encoded = _encode_comment(text)
    with zipfile.ZipFile(archive, "a") as zf:
        zf.comment = encoded
    return get_archive_comment(archive)


def get_entry_comment(archive: Path, name: str) -> str:
    """读 zip 包内单个文件的注释（学 Bandizip 文件注释）。"""
    if not archive.exists():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if not _is_zip(archive):
        raise ValueError("包内文件注释目前只支持 .zip")
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            if decode_zip_name(info) == name or info.filename == name:
                return _decode_comment(info.comment)
    raise ValueError(f"包里没有这个文件：{name}")


def set_entry_comment(archive: Path, name: str, text: str) -> str:
    """写 zip 包内单个文件的注释（重写包，保留包注释和其他条目注释）。"""
    get_entry_comment(archive, name)  # 先确认条目存在
    _encode_comment(text)            # 先确认不超长
    _rewrite_zip(archive, [], set(), entry_comments={name: text})
    return get_entry_comment(archive, name)


# ---------------- 压缩密码：强密码生成 + 加密密码箱 ----------------
# 学 Bandizip Pro / PeaZip 的密码管理器，但只管「压缩包密码」这一件事。
# 密码箱用标准库 hashlib/hmac/secrets：PBKDF2-HMAC-SHA256 派生密钥、
# HMAC 计数器流加密 + Encrypt-then-MAC 校验；主密码不对或文件被改
# 都会校验失败。文件权限尽量设 0600。主密码丢了无法找回（没后门）。

VAULT_DEFAULT_PATH = Path.home() / ".xiaogou-zip-vault.json"
_VAULT_ITERATIONS = 600_000


def generate_password(length: int = 20, symbols: bool = True) -> str:
    """生成强随机密码（secrets 取样，每类字符至少一个）。"""
    if length < 8:
        raise ValueError("密码长度至少 8 位（建议 16 位以上）")
    groups = [string.ascii_lowercase, string.ascii_uppercase, string.digits]
    if symbols:
        groups.append("!@#$%^&*()-_=+[]{}<>?")
    alphabet = "".join(groups)
    chars = [secrets.choice(group) for group in groups]
    chars += [secrets.choice(alphabet) for _ in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def password_strength(password: str) -> str:
    """粗略强度评级（长度 + 字符类别），给用户一个直观参考。"""
    if not password:
        return "空"
    classes = sum(bool(re.search(pattern, password)) for pattern in
                  (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    score = len(password) * classes
    if len(password) >= 16 and classes >= 3:
        return "强"
    if score >= 40:
        return "中"
    return "弱（建议用「生成强密码」）"


def _vault_keys(master: str, salt: bytes, nonce: bytes,
                iterations: int) -> tuple[bytes, bytes]:
    master_key = hashlib.pbkdf2_hmac(
        "sha256", master.encode("utf-8"), salt, iterations, dklen=32)
    enc_key = hmac.new(master_key, b"enc:" + nonce, hashlib.sha256).digest()
    mac_key = hmac.new(master_key, b"mac:" + nonce, hashlib.sha256).digest()
    return enc_key, mac_key


def _vault_xor(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    stream = bytearray()
    counter = 0
    while len(stream) < len(data):
        stream += hmac.new(enc_key, nonce + counter.to_bytes(8, "big"),
                           hashlib.sha256).digest()
        counter += 1
    return bytes(a ^ b for a, b in zip(data, stream))


def _vault_load(path: Path, master: str) -> tuple[dict, int]:
    """解密密码箱，返回 (entries, iterations)；不存在返回空箱。"""
    if not master:
        raise ValueError("主密码不能为空")
    if not path.exists():
        return {}, _VAULT_ITERATIONS
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        salt = base64.b64decode(doc["salt"])
        nonce = base64.b64decode(doc["nonce"])
        ciphertext = base64.b64decode(doc["ciphertext"])
        mac = base64.b64decode(doc["mac"])
        iterations = int(doc["iterations"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("密码箱文件损坏或不是本工具的密码箱") from exc
    enc_key, mac_key = _vault_keys(master, salt, nonce, iterations)
    expected = hmac.new(mac_key, salt + nonce + ciphertext,
                        hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise ValueError("主密码不对，或密码箱已被篡改")
    plaintext = _vault_xor(ciphertext, enc_key, nonce)
    try:
        entries = json.loads(plaintext.decode("utf-8"))["entries"]
    except (ValueError, KeyError, UnicodeDecodeError) as exc:
        raise ValueError("密码箱内容损坏") from exc
    return entries, iterations


def _vault_save(path: Path, master: str, entries: dict,
                iterations: int) -> None:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(16)
    enc_key, mac_key = _vault_keys(master, salt, nonce, iterations)
    plaintext = json.dumps({"entries": entries},
                           ensure_ascii=False).encode("utf-8")
    ciphertext = _vault_xor(plaintext, enc_key, nonce)
    mac = hmac.new(mac_key, salt + nonce + ciphertext,
                   hashlib.sha256).digest()
    doc = {"app": "xiaogou-zip-vault", "version": 1,
           "kdf": "pbkdf2-hmac-sha256", "iterations": iterations,
           "salt": base64.b64encode(salt).decode(),
           "nonce": base64.b64encode(nonce).decode(),
           "ciphertext": base64.b64encode(ciphertext).decode(),
           "mac": base64.b64encode(mac).decode()}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="zip-tool-vault-",
                                    dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def vault_add(path: Path, master: str, name: str, password: str,
              note: str = "", iterations: int | None = None) -> list[str]:
    """把一个压缩包密码存进加密密码箱（同名覆盖），返回全部名称。

    密码箱不存在时用 master 新建。主密码只用来派生密钥，不落盘。
    """
    if not name.strip():
        raise ValueError("名称不能为空（如「工作备份包」）")
    if not password:
        raise ValueError("要保存的压缩包密码不能为空")
    entries, existing_iterations = _vault_load(path, master)
    entries[name.strip()] = {"password": password, "note": note}
    _vault_save(path, master, entries,
                iterations or existing_iterations)
    return sorted(entries)


def vault_list(path: Path, master: str) -> list[str]:
    """列出密码箱里的名称（不显示密码本身）。"""
    entries, _iterations = _vault_load(path, master)
    return sorted(entries)


def vault_get(path: Path, master: str, name: str) -> str:
    """取出某个名称对应的压缩包密码。"""
    entries, _iterations = _vault_load(path, master)
    if name not in entries:
        raise ValueError(f"密码箱里没有「{name}」"
                         + (f"（现有：{'、'.join(sorted(entries))}）"
                            if entries else "（密码箱是空的）"))
    return entries[name]["password"]


def vault_remove(path: Path, master: str, name: str) -> list[str]:
    """从密码箱删除一条，返回剩余名称。"""
    entries, iterations = _vault_load(path, master)
    if name not in entries:
        raise ValueError(f"密码箱里没有「{name}」")
    del entries[name]
    _vault_save(path, master, entries, iterations)
    return sorted(entries)


@dataclass
class ArchiveCompare:
    only_left: list[str]
    only_right: list[str]
    changed: list[tuple[str, int, int]]  # name, left size, right size
    same: list[str]
    @property
    def identical(self) -> bool:
        return not (self.only_left or self.only_right or self.changed)

def compare_archives(left: Path, right: Path, hash_content: bool = False,
                     password: str | None = None) -> ArchiveCompare:
    """对比两个压缩包（学 PeaZip/WinRAR 包对比）：新增/删除/大小变化/相同。
    hash_content=True 时同名同大小也读内容算 SHA-256，抓同大小改内容；
    加密/读不了的条目按大小判定并在 changed 中以 -1 标记一侧不可读。"""
    def entries(a):
        d={}
        for e in inspect_archive(a):
            if not e.is_dir:
                d[e.name.replace("\\","/")] = e
        return d
    L,R=entries(left),entries(right)
    only_l=sorted(set(L)-set(R)); only_r=sorted(set(R)-set(L))
    changed=[]; same=[]
    for name in sorted(set(L)&set(R)):
        if L[name].size!=R[name].size:
            changed.append((name,L[name].size,R[name].size)); continue
        if hash_content:
            try:
                import hashlib
                hl=hashlib.sha256(read_archive_entry(left,name,password)).hexdigest()
                hr=hashlib.sha256(read_archive_entry(right,name,password)).hexdigest()
            except Exception:
                changed.append((name,-1,-1)); continue
            if hl!=hr:
                changed.append((name,L[name].size,R[name].size)); continue
        same.append(name)
    return ArchiveCompare(only_l,only_r,changed,same)
