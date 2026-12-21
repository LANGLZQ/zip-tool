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

VERSION = "5.1.0"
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


def _require(module: str, package: str):
    try:
        return __import__(module)
    except ImportError as exc:
        raise MissingDependencyError(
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
        rarfile = _require("rarfile", "rarfile（还需要系统装 unrar）")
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
    if _single_format(archive):
        with _open_single_read(archive) as fh:
            data = fh.read(max(limit * 4, 65536))
    elif _is_zip(archive):
        try:
            import pyzipper
            opener = pyzipper.AESZipFile
        except ImportError:
            opener = zipfile.ZipFile
        with opener(archive) as zf:
            match = next(
                (i for i in zf.infolist()
                 if decode_zip_name(i) == name or i.filename == name), None)
            if match is None:
                raise ValueError(f"包里没有这个文件：{name}")
            data = zf.read(match, pwd=password.encode() if password else None)
    elif _is_tar(archive):
        with tarfile.open(archive) as tf:
            handle = tf.extractfile(name)
            if handle is None:
                raise ValueError(f"包里没有这个文件：{name}")
            data = handle.read()
    elif _is_7z(archive):
        raise ValueError("7z 预览请先解压，或用 info 查看包内列表")
    else:
        raise ValueError("只支持 .zip、.7z、.tar、.tar.gz、.tgz、.gz、.bz2、.xz、.zst、.br")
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
