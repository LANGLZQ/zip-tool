"""Windows 兼容增强（助手四 2026-12-23，独立模块防覆盖）。

学 Bandizip 代码页切换 / 7-Zip -mcp / WinRAR 名称编码（只学思路）：
- fix_zip_names: 按指定代码页重解旧 zip 条目名，重写为 UTF-8 名新包
- windows_name_issues: 解压前查 Windows 保留名/非法字符/尾随点空格/
  大小写冲突/超长路径（NanaZip/7-Zip Windows 集成思路）
- doctor_report: 环境诊断（控制台编码/长路径/可选依赖/tkinter）
- ensure_utf8_stdio: Windows 控制台中文输出不崩（errors=replace 兜底）
无广告无捆绑；只用标准库。
"""
from __future__ import annotations
import codecs, importlib.util, locale, os, platform, shutil, sys, zipfile
from dataclasses import dataclass, field
from pathlib import Path

CODEPAGES = {"936": "gbk", "gbk": "gbk", "gb2312": "gbk", "950": "big5",
             "big5": "big5", "932": "shift_jis", "shift_jis": "shift_jis",
             "shift-jis": "shift_jis", "949": "euc_kr", "euc_kr": "euc_kr",
             "437": "cp437", "cp437": "cp437", "866": "cp866",
             "1251": "cp1251", "1252": "cp1252", "utf-8": "utf-8", "utf8": "utf-8"}
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
ILLEGAL = set('<>:"|?*')

def ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass  # 重定向/无 reconfigure 时不崩

def normalize_codepage(name: str) -> str:
    key = str(name).strip().lower()
    if key in CODEPAGES:
        return CODEPAGES[key]
    try:
        return codecs.lookup(key).name
    except LookupError:
        raise ValueError(f"不支持的代码页：{name}（可用 936/gbk、950/big5、932/shift_jis、949、437 等）")

@dataclass
class FixNamesResult:
    output: Path; renamed: list = field(default_factory=list); kept: int = 0

def _redecode(info: zipfile.ZipInfo, codec: str) -> str:
    if info.flag_bits & 0x800:  # 已是 UTF-8 名，不动
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    if all(b < 0x80 for b in raw):
        return info.filename
    try:
        return raw.decode(codec)
    except (UnicodeDecodeError, LookupError):
        return info.filename

def fix_zip_names(source: Path, output: Path, codepage: str = "936") -> FixNamesResult:
    """按代码页修复条目名并重写为 UTF-8 zip；不覆盖源包，失败不留半截。"""
    source, output = Path(source), Path(output)
    if not source.is_file():
        raise FileNotFoundError(f"找不到压缩包：{source}")
    if os.path.abspath(source) == os.path.abspath(output):
        raise ValueError("输出不能与源包相同，请换个文件名")
    codec = normalize_codepage(codepage)
    tmp = output.with_name(output.name + ".tmp-fix")
    renamed, kept, seen = [], 0, {}
    try:
        with zipfile.ZipFile(source) as zin:
            if any(i.flag_bits & 0x1 for i in zin.infolist()):
                raise ValueError("包内有加密条目，无法重写修复（先解密解压再重压）")
            output.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
                zout.comment = zin.comment
                for info in zin.infolist():
                    new = _redecode(info, codec).replace("\\", "/")
                    if new != info.filename:
                        renamed.append((info.filename, new))
                    else:
                        kept += 1
                    # 重名（含大小写冲突，Windows 上会互覆）自动加 -2/-3
                    key = new.lower().rstrip("/")
                    if key in seen and not new.endswith("/"):
                        seen[key] += 1
                        p = Path(new); new = str(p.with_name(f"{p.stem}-{seen[key]}{p.suffix}")).replace("\\", "/")
                    else:
                        seen[key] = 1
                    zi = zipfile.ZipInfo(new, date_time=info.date_time)
                    zi.external_attr, zi.create_system = info.external_attr, info.create_system
                    zi.comment = info.comment
                    zi.compress_type = zipfile.ZIP_DEFLATED if not info.is_dir() else zipfile.ZIP_STORED
                    zout.writestr(zi, b"" if info.is_dir() else zin.read(info))
        os.replace(tmp, output)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return FixNamesResult(output=output, renamed=renamed, kept=kept)

def windows_name_issues(names, base_dir: str = "") -> list[str]:
    """查一批包内/待解压路径在 Windows 上会不会出事。"""
    issues, seen = [], {}
    for name in names:
        n = str(name).replace("\\", "/")
        full = (base_dir.rstrip("/\\") + "\\" + n.replace("/", "\\")) if base_dir else n
        if len(full) > 259:
            issues.append(f"路径超长（{len(full)} 字符，旧 Windows 上限 259）：{n}")
        for part in n.split("/"):
            if not part or part in (".", ".."):
                continue
            stem = part.split(".")[0].upper()
            if stem in RESERVED:
                issues.append(f"Windows 保留名 {part}：{n}")
            if part != part.rstrip(". "):
                issues.append(f"结尾有点/空格（Windows 会吞掉）：{n}")
            bad = sorted(set(part) & ILLEGAL) + [c for c in part if ord(c) < 32]
            if bad:
                issues.append(f"含 Windows 非法字符 {''.join(bad)!r}：{n}")
            if len(part.encode("utf-8", "ignore")) > 255:
                issues.append(f"单段文件名过长：{n}")
        key = n.lower().rstrip("/")
        if key in seen and seen[key] != n:
            issues.append(f"大小写冲突（Windows 上互覆）：{seen[key]} 与 {n}")
        seen.setdefault(key, n)
    return issues

def check_archive_windows(archive: Path, base_dir: str = "") -> list[str]:
    archive = Path(archive)
    if not archive.is_file():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            names = [i.filename for i in z.infolist()]
    else:  # tar 家族
        import tarfile
        try:
            with tarfile.open(archive) as t:
                names = t.getnames()
        except tarfile.TarError:
            raise ValueError(f"只支持检查 zip/tar 包：{archive.name}")
    return windows_name_issues(names, base_dir=base_dir)

def doctor_report() -> list[str]:
    lines = [f"系统：{platform.system()} {platform.release()}（{platform.machine()}）",
             f"Python：{platform.python_version()}",
             f"控制台编码：stdout={getattr(sys.stdout, 'encoding', '?')}，区域={locale.getpreferredencoding(False)}",
             f"文件系统编码：{sys.getfilesystemencoding()}"]
    if os.name == "nt":
        lines.append("Windows 长路径：解压深目录若报错，请开启系统长路径支持或解到短路径（如 C:\\x）")
        lines.append("Windows 字体：界面中文靠系统字体（微软雅黑等），缺字时装系统语言包")
    for mod, label in [("py7zr", "7z"), ("pyzipper", "ZIP AES 密码"), ("rarfile", "RAR 解压"),
                       ("pycdlib", "ISO"), ("zstandard", ".zst"), ("brotli", ".br"),
                       ("PIL", "图片转换"), ("tkinter", "图形界面"), ("tkinterdnd2", "界面拖拽")]:
        lines.append(f"{'✅' if importlib.util.find_spec(mod) else '— 未装（可选）'} {label}（{mod}）")
    lines.append(f"临时目录可写：{'✅' if os.access(shutil.os.environ.get('TEMP', '/tmp'), os.W_OK) else '❌'}")
    lines.append("承诺：无广告、无捆绑、无弹窗")
    return lines
