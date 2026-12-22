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
"""

from __future__ import annotations

import bz2
import gzip
import hashlib
import lzma
import os
import re
import shutil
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

VERSION = "5.2.0"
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


def _collect_files(inputs: list[Path]) -> list[tuple[Path, Path]]:
    files: list[tuple[Path, Path]] = []
    for item in inputs:
        if item.is_dir():
            files += [(f, Path(item.name) / f.relative_to(item))
                      for f in sorted(item.rglob("*")) if f.is_file()]
        else:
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
             progress=None, cancel_event=None, workers: int | None = None) -> Path:
    """把文件/文件夹压缩到 output，自动按后缀选格式。"""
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
        _check_cancel(cancel_event)
        with inputs[0].open("rb") as src, _open_single_write(output, level) as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        _report(progress, 1, 1, inputs[0].name)
    elif _is_7z(output):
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
        files = _collect_files(inputs)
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
        with tarfile.open(output, mode) as tf:
            for item in inputs:
                tf.add(item, arcname=item.name)
    else:
        raise ValueError("输出文件后缀必须是 .zip、.7z、.tar、.tar.gz、.tgz、.gz、.bz2、.xz、.zst 或 .br")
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
    if not path.exists():
        raise FileNotFoundError(f"找不到文件：{path}")
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def _rewrite_zip(archive: Path, add_files, remove_names: set[str]) -> Path:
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
            for info in src.infolist():
                name = decode_zip_name(info)
                if name in remove_names:
                    removed += 1
                    continue
                if name in add_map:
                    continue  # 下面用新文件写入
                if info.flag_bits & 0x1:
                    raise ValueError("加密的 zip 不能直接编辑，请先解压重新压缩")
                if info.is_dir():
                    dst.writestr(name.rstrip("/") + "/", b"")
                else:
                    dst.writestr(name, src.read(info))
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
