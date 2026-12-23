"""命令行层：解析参数，调用 core/gui。"""
from __future__ import annotations

import argparse
import getpass
import sys
import tarfile
import zipfile
from pathlib import Path

from .core import (HASH_ALGORITHMS, VAULT_DEFAULT_PATH, VERSION,
                   batch_convert_images, batch_extract, browse_directory, compare_archives,
                   compress, compress_clipboard_files, compress_separate,
                   convert_archive, create_checksum_manifest,
                   find_duplicates, format_size, hash_file, search_archive,
                   verify_checksum_manifest,
                   describe_image_file, extract, extract_archive_images,
                   extract_selected, generate_password, get_archive_comment,
                   get_entry_comment, inspect_archive, join_parts,
                   list_archive_images, list_contents,
                   parse_clipboard_file_list, password_strength,
                   preview_entry, read_clipboard_file_paths, repair_zip,
                   safety_report, set_archive_comment, set_entry_comment,
                   sha256_file, smart_extract, split_file, test_archive,
                   vault_add, vault_get, vault_list, vault_remove,
                   write_context_menu, zip_add, zip_remove)
from .gui import run_gui
from .win_extra import (check_archive_windows, doctor_report,
                        ensure_utf8_stdio, fix_zip_names)


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()  # Windows 控制台中文/emoji 不崩
    parser = argparse.ArgumentParser(description="小狗压缩工具：压缩 / 解压 / 查看")
    sub = parser.add_subparsers(dest="command", required=True)

    p_compress = sub.add_parser("compress", help="压缩文件或文件夹")
    p_compress.add_argument("output", type=Path, help="输出压缩包，如 out.zip / out.tar.gz")
    p_compress.add_argument("inputs", nargs="+", type=Path, help="要压缩的文件或文件夹")
    p_compress.add_argument("--level", type=int, default=9, help="压缩等级 0-9，默认 9")
    p_compress.add_argument("--password", nargs="?", const="__PROMPT__", help="AES 加密密码；不写值则弹窗式输入，不进命令历史")
    p_compress.add_argument("--workers", type=int, default=None, help="并行压缩线程数，默认自动，1 为串行")
    p_compress.add_argument("--comment", default=None, help="压缩包注释/笔记（仅 .zip，学 Bandizip/WinRAR）")
    p_compress.add_argument("--exclude", action="append", default=[],
                            help="排除规则，可重复，如 --exclude '*.log' --exclude 'build/'（学 PeaZip）")
    p_compress.add_argument("--clean-junk", action="store_true",
                            help="排除 .DS_Store/__MACOSX/Thumbs.db 等系统垃圾（学 Keka）")

    p_extract = sub.add_parser("extract", help="解压")
    p_extract.add_argument("archive", type=Path)
    p_extract.add_argument("output_dir", type=Path)
    p_extract.add_argument("--password", nargs="?", const="__PROMPT__", help="解压密码；不写值则输入时不回显")

    p_smart = sub.add_parser("smart", help="智能解压（多个顶层文件自动建文件夹）")
    p_smart.add_argument("archive", type=Path)
    p_smart.add_argument("output_dir", type=Path)
    p_smart.add_argument("--password", nargs="?", const="__PROMPT__", help="解压密码；不写值则输入时不回显")

    p_list = sub.add_parser("list", help="查看压缩包内容")
    p_list.add_argument("archive", type=Path)

    p_info = sub.add_parser("info", help="包内大小、压缩率和安全报告")
    p_info.add_argument("archive", type=Path)

    p_test = sub.add_parser("test", help="完整性测试")
    p_test.add_argument("archive", type=Path)

    p_hash = sub.add_parser("hash", help="计算文件哈希（学 NanaZip 多哈希）")
    p_hash.add_argument("files", nargs="+", type=Path)
    p_hash.add_argument("--algorithm", default="sha256",
                        choices=list(HASH_ALGORITHMS), help="默认 sha256")

    p_split = sub.add_parser("split", help="分卷切割")
    p_split.add_argument("file", type=Path)
    p_split.add_argument("part_mb", type=float, help="每卷大小（MB）")

    p_join = sub.add_parser("join", help="合并分卷")
    p_join.add_argument("first_part", type=Path)
    p_join.add_argument("output", type=Path)

    p_preview = sub.add_parser("preview", help="预览包内文本文件")
    p_preview.add_argument("archive", type=Path)
    p_preview.add_argument("name", help="包内文件名")
    p_preview.add_argument("--password", nargs="?", const="__PROMPT__", help="解压密码")

    p_menu = sub.add_parser("context-menu", help="生成右键菜单安装文件")
    p_menu.add_argument("output_dir", type=Path)
    p_menu.add_argument("--platform", choices=["windows", "linux"], default="windows")

    p_convert = sub.add_parser("convert", help="格式转换，如 zip 转 tar.gz")
    p_convert.add_argument("source", type=Path)
    p_convert.add_argument("output", type=Path)
    p_convert.add_argument("--level", type=int, default=9)
    p_convert.add_argument("--workers", type=int, default=None)
    p_convert.add_argument("--password", nargs="?", const="__PROMPT__", help="源包密码")

    p_add = sub.add_parser("add", help="往 zip 包里加文件")
    p_add.add_argument("archive", type=Path)
    p_add.add_argument("inputs", nargs="+", type=Path)

    p_remove = sub.add_parser("remove", help="从 zip 包里删文件")
    p_remove.add_argument("archive", type=Path)
    p_remove.add_argument("names", nargs="+", help="包内文件名")

    p_repair = sub.add_parser("repair", help="抢救中央目录损坏/截断的 zip")
    p_repair.add_argument("archive", type=Path, help="损坏的 zip")
    p_repair.add_argument("output", type=Path, help="抢救出的新 zip")

    p_batch = sub.add_parser("batch-extract", help="批量智能解压，每个包一个子目录")
    p_batch.add_argument("output_dir", type=Path)
    p_batch.add_argument("archives", nargs="+", type=Path, help="要解压的压缩包")
    p_batch.add_argument("--password", nargs="?", const="__PROMPT__", help="解压密码；不写值则输入时不回显")

    p_images = sub.add_parser("images", help="不解压列出包内图片及尺寸（学 HoneyView）")
    p_images.add_argument("archive", type=Path)
    p_images.add_argument("--extract-dir", type=Path, default=None,
                          help="顺便把包内图片全部提取到这个目录")
    p_images.add_argument("--password", nargs="?", const="__PROMPT__", help="解压密码；不写值则输入时不回显")

    p_img_info = sub.add_parser("image-info", help="看本地图片的格式/尺寸/大小")
    p_img_info.add_argument("files", nargs="+", type=Path)

    p_img_convert = sub.add_parser(
        "image-convert", aliases=["img-convert"],
        help="批量图片格式转换/压缩（jpg/png/webp/bmp 互转，需 Pillow）")
    p_img_convert.add_argument("output_dir", type=Path, help="输出目录")
    p_img_convert.add_argument("inputs", nargs="+", type=Path,
                               help="图片文件或装图片的文件夹")
    p_img_convert.add_argument("--format", default="webp",
                               choices=["jpg", "jpeg", "png", "webp", "bmp", "gif", "tiff"],
                               help="输出格式，默认 webp")
    p_img_convert.add_argument("--quality", type=int, default=85,
                               help="质量 1-100（主要影响 jpg/webp），默认 85")
    p_img_convert.add_argument("--max-width", type=int, default=None,
                               help="最大宽度（像素），只缩小不放大")
    p_img_convert.add_argument("--max-height", type=int, default=None,
                               help="最大高度（像素），只缩小不放大")
    p_img_convert.add_argument("--scale", type=float, default=None,
                               help="缩放百分比，如 50 缩一半")


    p_browse = sub.add_parser("browse", help="文件管理器式浏览目录（学 7-Zip/PeaZip 双栏）")
    p_browse.add_argument("directory", nargs="?", type=Path, default=Path("."))
    p_browse.add_argument("--hidden", action="store_true", help="显示隐藏文件")
    p_browse.add_argument("--filter", default="", help="按名字过滤（子串）")
    p_browse.add_argument("--sort", choices=["name", "size", "time"], default="name")

    p_extract_sel = sub.add_parser("extract-selected", help="只解压包里选中的条目")
    p_extract_sel.add_argument("archive", type=Path)
    p_extract_sel.add_argument("output_dir", type=Path)
    p_extract_sel.add_argument("names", nargs="+", help="包内条目名（文件夹连同其下文件）")
    p_extract_sel.add_argument("--password", nargs="?", const="__PROMPT__", help="解压密码；不写值则输入时不回显")

    p_clip_list = sub.add_parser("clipboard-list", help="看剪贴板文件列表解析出哪些路径")
    p_clip_list.add_argument("--list-file", type=Path, default=None, help="从文件读路径列表（模拟剪贴板）")
    p_clip_list.add_argument("--stdin", action="store_true", help="从标准输入读路径列表（模拟剪贴板）")

    p_clip = sub.add_parser("clipboard-compress", help="粘贴剪贴板文件列表并压缩（学 WinRAR）")
    p_clip.add_argument("output", type=Path, help="输出压缩包，如 out.zip")
    p_clip.add_argument("--list-file", type=Path, default=None, help="从文件读路径列表（模拟剪贴板）")
    p_clip.add_argument("--stdin", action="store_true", help="从标准输入读路径列表（模拟剪贴板）")
    p_clip.add_argument("--level", type=int, default=9)
    p_clip.add_argument("--password", nargs="?", const="__PROMPT__", help="加密密码；不写值则输入时不回显")
    p_clip.add_argument("--comment", default=None, help="压缩包注释/笔记（仅 .zip）")
    p_clip.add_argument("--exclude", action="append", default=[],
                        help="排除规则，可重复，如 --exclude '*.log'")
    p_clip.add_argument("--clean-junk", action="store_true",
                        help="排除系统垃圾文件（学 Keka）")

    p_comment = sub.add_parser("comment", help="读/写压缩包注释/笔记（学 Bandizip/PeaZip）")
    p_comment.add_argument("archive", type=Path)
    p_comment.add_argument("--set", dest="set_text", default=None, help="写入注释文本")
    p_comment.add_argument("--set-file", type=Path, default=None, help="从文本文件读注释写入")
    p_comment.add_argument("--clear", action="store_true", help="清除注释")
    p_comment.add_argument("--entry", default=None, help="包内文件名：读/写该文件的注释")

    p_pwgen = sub.add_parser("password-gen", help="生成强随机密码")
    p_pwgen.add_argument("--length", type=int, default=20)
    p_pwgen.add_argument("--no-symbols", action="store_true", help="不要符号字符")

    p_vault_add = sub.add_parser("vault-add", help="把压缩包密码存进加密密码箱（学 Bandizip Pro/PeaZip）")
    p_vault_add.add_argument("name", help="名称，如 工作备份包")
    p_vault_add.add_argument("--vault", type=Path, default=VAULT_DEFAULT_PATH)
    p_vault_add.add_argument("--note", default="", help="备注")
    p_vault_list = sub.add_parser("vault-list", help="列出密码箱里的名称（不显示密码）")
    p_vault_list.add_argument("--vault", type=Path, default=VAULT_DEFAULT_PATH)
    p_vault_get = sub.add_parser("vault-get", help="取出密码箱里某个压缩包密码")
    p_vault_get.add_argument("name")
    p_vault_get.add_argument("--vault", type=Path, default=VAULT_DEFAULT_PATH)
    p_vault_remove = sub.add_parser("vault-remove", help="从密码箱删除一条")
    p_vault_remove.add_argument("name")
    p_vault_remove.add_argument("--vault", type=Path, default=VAULT_DEFAULT_PATH)

    p_dup = sub.add_parser("duplicates", help="查找重复文件，只报告不删除（学 PeaZip）")
    p_dup.add_argument("inputs", nargs="+", type=Path, help="文件或文件夹")
    p_dup.add_argument("--min-size", type=int, default=1,
                       help="只看不小于这个字节数的文件，默认 1")
    p_dup.add_argument("--algorithm", default="sha256",
                       choices=[a for a in HASH_ALGORITHMS if a != "crc32"])

    p_search = sub.add_parser("search", help="包内搜索文件名/内容（学 PeaZip/好压）")
    p_search.add_argument("archive", type=Path)
    p_search.add_argument("query", help="关键词（--regex 时是正则）")
    p_search.add_argument("--content", action="store_true",
                          help="连文本内容一起搜（大文件/二进制自动跳过）")
    p_search.add_argument("--regex", action="store_true", help="按正则搜索")
    p_search.add_argument("--case-sensitive", action="store_true",
                          help="区分大小写（默认不区分）")
    p_search.add_argument("--password", nargs="?", const="__PROMPT__",
                          help="解压密码；不写值则输入时不回显")

    p_ck_create = sub.add_parser(
        "checksum-create", help="生成校验清单（sha256sum 兼容格式）")
    p_ck_create.add_argument("output", type=Path, help="清单文件，如 清单.sha256")
    p_ck_create.add_argument("inputs", nargs="+", type=Path)
    p_ck_create.add_argument("--algorithm", default="sha256",
                             choices=[a for a in HASH_ALGORITHMS
                                      if a != "crc32"])
    p_ck_verify = sub.add_parser("checksum-verify", help="验证校验清单")
    p_ck_verify.add_argument("manifest", type=Path)
    p_ck_verify.add_argument("--algorithm", default=None,
                             choices=list(HASH_ALGORITHMS),
                             help="不写则按清单后缀/哈希长度推断")

    p_sep = sub.add_parser(
        "compress-separate", help="分别压缩：每个文件/文件夹各一个包（学 PeaZip）")
    p_sep.add_argument("output_dir", type=Path)
    p_sep.add_argument("inputs", nargs="+", type=Path)
    p_sep.add_argument("--format", default="zip",
                       choices=["zip", "7z", "tar", "tar.gz", "tgz",
                                "tar.bz2", "tar.xz"])
    p_sep.add_argument("--level", type=int, default=9)
    p_sep.add_argument("--password", nargs="?", const="__PROMPT__",
                       help="加密密码；不写值则输入时不回显")
    p_sep.add_argument("--exclude", action="append", default=[])
    p_sep.add_argument("--clean-junk", action="store_true")

    p_cmp = sub.add_parser("compare", help="对比两个压缩包：新增/删除/变化（学 PeaZip）")
    p_cmp.add_argument("left", type=Path); p_cmp.add_argument("right", type=Path)
    p_cmp.add_argument("--hash", action="store_true", help="同名同大小也算内容哈希")
    p_cmp.add_argument("--password", nargs="?", const="__PROMPT__")
    p_fix = sub.add_parser("fix-names", help="按代码页修复乱码包名并转 UTF-8（学 Bandizip/7-Zip -mcp）")
    p_fix.add_argument("archive", type=Path); p_fix.add_argument("output", type=Path)
    p_fix.add_argument("--codepage", default="936", help="936=简体GBK 950=繁体Big5 932=日文 949=韩文，默认936")
    p_wc = sub.add_parser("windows-check", help="查包内名字在 Windows 上会不会出事（保留名/非法字符/超长/大小写冲突）")
    p_wc.add_argument("archive", type=Path)
    p_wc.add_argument("--base-dir", default="", help="打算解压到的目录，用于算总路径长度")
    sub.add_parser("doctor", help="环境诊断：编码/可选依赖/Windows 注意事项")
    sub.add_parser("gui", help="打开图形界面")
    sub.add_parser("version", help="显示版本")

    args = parser.parse_args(argv)
    if getattr(args, "password", None) == "__PROMPT__":
        args.password = getpass.getpass("请输入密码（输入时不显示）：")

    def clipboard_paths():
        # --list-file/--stdin 是剪贴板模拟入口（脚本/无桌面环境也能用）
        if getattr(args, "list_file", None) is not None:
            return parse_clipboard_file_list(
                args.list_file.read_text(encoding="utf-8"))
        if getattr(args, "stdin", False):
            return parse_clipboard_file_list(sys.stdin.read())
        return read_clipboard_file_paths()

    def vault_master(confirm_new=False):
        # 主密码只走隐藏输入，不进命令历史；新建密码箱时确认一遍防打错
        master = getpass.getpass("请输入密码箱主密码（输入时不显示）：")
        if confirm_new and not args.vault.exists():
            again = getpass.getpass("新建密码箱，请再输入一遍主密码：")
            if master != again:
                raise ValueError("两次主密码不一致，已取消（密码箱未创建）")
        return master

    try:
        if args.command == "compress":
            result = compress(args.output, args.inputs, level=args.level, password=args.password, workers=args.workers, comment=args.comment, exclude=args.exclude, clean_junk=args.clean_junk)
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
            problems = safety_report(args.archive, entries=entries)
            print("安全检查：" + ("；".join(problems) if problems else "没发现问题 ✅"))
            try:
                comment = get_archive_comment(args.archive)
            except ValueError:
                comment = ""
            if comment:
                print(f"压缩包注释：{comment}")
        elif args.command == "test":
            ok = test_archive(args.archive)
            print("完整性测试：" + ("通过 ✅" if ok else "失败 ❌"))
            return 0 if ok else 1
        elif args.command == "hash":
            for file in args.files:
                digest = hash_file(file, args.algorithm)
                print(digest if len(args.files) == 1
                      else f"{digest}  {file}")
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
        elif args.command == "context-menu":
            result = write_context_menu(args.output_dir, platform=args.platform)
            print(f"右键菜单文件已生成：{result}")
        elif args.command == "convert":
            result = convert_archive(args.source, args.output, password=args.password,
                                     level=args.level, workers=args.workers)
            print(f"转换完成：{result}（{result.stat().st_size} 字节）")
        elif args.command == "add":
            result = zip_add(args.archive, args.inputs)
            print(f"已加入，包内现在有：{'、'.join(list_contents(result))}")
        elif args.command == "remove":
            result = zip_remove(args.archive, args.names)
            print(f"已删除，包内现在有：{'、'.join(list_contents(result))}")
        elif args.command == "repair":
            result = repair_zip(args.archive, args.output)
            print(f"抢救完成：成功 {result.rescued} 个，跳过 {result.skipped} 个 -> {result.output}")
            for name in result.skipped_names:
                print(f"  跳过：{name}")
            return 0 if result.rescued else 1
        elif args.command == "batch-extract":
            results = batch_extract(args.archives, args.output_dir, password=args.password)
            failed = 0
            for item in results:
                if item.ok:
                    print(f"✅ {item.archive} -> {item.output_dir}")
                else:
                    failed += 1
                    print(f"❌ {item.archive}：{item.error}")
            print(f"批量解压完成：成功 {len(results) - failed} 个，失败 {failed} 个")
            return 1 if failed else 0
        elif args.command == "images":
            images = list_archive_images(args.archive, password=args.password)
            if not images:
                print("包里没有图片")
            for image in images:
                print(image.describe())
            if images:
                total = sum(i.size for i in images)
                print(f"共 {len(images)} 张图片，合计 {total} 字节")
            if args.extract_dir is not None:
                results = extract_archive_images(
                    args.archive, args.extract_dir, password=args.password)
                failed = 0
                for item in results:
                    if item.ok:
                        print(f"✅ {item.name} -> {item.output}")
                    else:
                        failed += 1
                        print(f"❌ {item.name}：{item.error}")
                print(f"提取完成：成功 {len(results) - failed} 张，失败 {failed} 张")
                return 1 if failed else 0
        elif args.command == "image-info":
            failed = 0
            for file in args.files:
                try:
                    print(describe_image_file(file).describe())
                except (FileNotFoundError, ValueError) as exc:
                    failed += 1
                    print(f"❌ {file}：{exc}")
            return 1 if failed else 0
        elif args.command in ("image-convert", "img-convert"):
            results = batch_convert_images(
                args.inputs, args.output_dir, fmt=args.format,
                quality=args.quality, max_width=args.max_width,
                max_height=args.max_height, scale=args.scale)
            failed = 0
            for item in results:
                if item.ok:
                    saved = item.source_size - item.output_size
                    note = f"（{item.note}）" if item.note else ""
                    print(f"✅ {item.source.name} -> {item.output} "
                          f"{item.width}x{item.height}，"
                          f"{item.source_size} -> {item.output_size} 字节"
                          f"（{'省' if saved >= 0 else '多'} {abs(saved)} 字节）{note}")
                else:
                    failed += 1
                    print(f"❌ {item.source}：{item.error}")
            print(f"批量图片转换完成：成功 {len(results) - failed} 张，失败 {failed} 张")
            return 1 if failed else 0

        elif args.command == "browse":
            entries = browse_directory(args.directory, show_hidden=args.hidden,
                                       filter_text=args.filter, sort=args.sort)
            print(f"📁 {args.directory.resolve()}（{len(entries)} 项）")
            for entry in entries:
                print("  " + entry.describe())
            archives = [e for e in entries if e.is_archive]
            if archives:
                print(f"其中压缩包 {len(archives)} 个，可用 list/info/extract-selected 查看或选中解压")
        elif args.command == "extract-selected":
            written = extract_selected(args.archive, args.names, args.output_dir,
                                       password=args.password)
            for path in written:
                print(f"✅ {path}")
            print(f"选中解压完成：{len(written)} 个文件 -> {args.output_dir}")
        elif args.command == "clipboard-list":
            paths = clipboard_paths()
            if not paths:
                print("剪贴板里没有文件列表（先在文件管理器里复制文件）")
                return 1
            for path in paths:
                print(f"{'✅' if path.exists() else '❌ 不存在'} {path}")
            print(f"共 {len(paths)} 个路径")
        elif args.command == "clipboard-compress":
            result = compress_clipboard_files(
                args.output, paths=clipboard_paths(), level=args.level,
                password=args.password, comment=args.comment,
                exclude=args.exclude, clean_junk=args.clean_junk)
            for path in result.missing:
                print(f"⚠️ 跳过不存在的路径：{path}")
            print(f"剪贴板粘贴压缩完成：{len(result.used)} 个文件 -> "
                  f"{result.output}（{result.output.stat().st_size} 字节）")
        elif args.command == "comment":
            if args.clear:
                text = ""
            elif args.set_file is not None:
                text = args.set_file.read_text(encoding="utf-8")
            else:
                text = args.set_text
            if text is None:
                comment = (get_entry_comment(args.archive, args.entry)
                           if args.entry else get_archive_comment(args.archive))
                print(comment if comment else "（没有注释）")
            elif args.entry:
                set_entry_comment(args.archive, args.entry, text)
                print(f"已写入包内文件注释：{args.entry}")
            else:
                set_archive_comment(args.archive, text)
                print("已清除压缩包注释" if not text else "已写入压缩包注释")
        elif args.command == "password-gen":
            generated = generate_password(args.length,
                                          symbols=not args.no_symbols)
            print(generated)
            print(f"强度：{password_strength(generated)}（{len(generated)} 位）",
                  file=sys.stderr)
        elif args.command == "vault-add":
            master = vault_master(confirm_new=True)
            archive_password = getpass.getpass(
                "请输入要保存的压缩包密码（输入时不显示）：")
            names = vault_add(args.vault, master, args.name,
                              archive_password, note=args.note)
            print(f"已存入密码箱「{args.name}」（箱里共 {len(names)} 条："
                  f"{'、'.join(names)}）")
        elif args.command == "vault-list":
            names = vault_list(args.vault, vault_master())
            print("密码箱是空的" if not names
                  else "密码箱里有：" + "、".join(names))
        elif args.command == "vault-get":
            print(vault_get(args.vault, vault_master(), args.name))
        elif args.command == "vault-remove":
            names = vault_remove(args.vault, vault_master(), args.name)
            print(f"已删除「{args.name}」（箱里还剩 {len(names)} 条）")
        elif args.command == "duplicates":
            groups = find_duplicates(args.inputs, min_size=args.min_size,
                                     algorithm=args.algorithm)
            if not groups:
                print("没发现重复文件 ✅")
            for group in groups:
                print(group.describe())
            if groups:
                wasted = sum(g.wasted_bytes for g in groups)
                print(f"共 {len(groups)} 组重复，只留一份可省 "
                      f"{format_size(wasted)}（本工具只报告，不自动删除）")
        elif args.command == "search":
            result = search_archive(
                args.archive, args.query, regex=args.regex,
                content=args.content, case_sensitive=args.case_sensitive,
                password=args.password)
            for hit in result.hits:
                print(hit.describe())
            notes = []
            if args.content:
                notes.append(f"搜了 {result.scanned} 个条目的内容")
                if result.skipped_large:
                    notes.append(f"跳过超大 {result.skipped_large} 个")
                if result.skipped_binary:
                    notes.append(f"跳过二进制 {result.skipped_binary} 个")
                if result.unreadable:
                    notes.append(f"读不了 {result.unreadable} 个（加密/损坏）")
            print(f"找到 {len(result.hits)} 个命中"
                  + (f"（{'，'.join(notes)}）" if notes else ""))
            return 0 if result.hits else 1
        elif args.command == "checksum-create":
            entries = create_checksum_manifest(
                args.output, args.inputs, algorithm=args.algorithm)
            print(f"校验清单已生成：{args.output}（{len(entries)} 个文件，"
                  f"{args.algorithm}，sha256sum -c 也能验）")
        elif args.command == "checksum-verify":
            results = verify_checksum_manifest(
                args.manifest, algorithm=args.algorithm)
            for entry in results:
                print(entry.describe())
            failed = [r for r in results if r.status != "ok"]
            print(f"校验完成：通过 {len(results) - len(failed)} 个，"
                  f"失败 {len(failed)} 个")
            return 1 if failed else 0
        elif args.command == "compress-separate":
            results = compress_separate(
                args.output_dir, args.inputs, fmt=args.format,
                level=args.level, password=args.password,
                exclude=args.exclude, clean_junk=args.clean_junk)
            failed = 0
            for item in results:
                if item.ok:
                    print(f"✅ {item.source} -> {item.output}")
                else:
                    failed += 1
                    print(f"❌ {item.source}：{item.error}")
            print(f"分别压缩完成：成功 {len(results) - failed} 个，"
                  f"失败 {failed} 个")
            return 1 if failed else 0
        elif args.command == "compare":
            r = compare_archives(args.left, args.right, hash_content=args.hash, password=args.password)
            for n in r.only_left: print(f"只在左包: {n}")
            for n in r.only_right: print(f"只在右包: {n}")
            for n,a,b in r.changed: print(f"已变化: {n} ({a} -> {b} 字节)" if a>=0 else f"已变化/不可读: {n}")
            print(f"相同 {len(r.same)} 个, 只左 {len(r.only_left)}, 只右 {len(r.only_right)}, 变化 {len(r.changed)}")
            return 0 if r.identical else 1
        elif args.command == "fix-names":
            r = fix_zip_names(args.archive, args.output, codepage=args.codepage)
            for old, new in r.renamed: print(f"修复：{old} -> {new}")
            print(f"完成：修复 {len(r.renamed)} 个，原样保留 {r.kept} 个 -> {r.output}")
        elif args.command == "windows-check":
            issues = check_archive_windows(args.archive, base_dir=args.base_dir)
            for i in issues: print(f"⚠️ {i}")
            print("Windows 检查：" + (f"发现 {len(issues)} 个问题" if issues else "没问题 ✅"))
            return 1 if issues else 0
        elif args.command == "doctor":
            for line in doctor_report(): print(line)
        elif args.command == "version":
            print(f"小狗压缩工具 v{VERSION}")
        elif args.command == "gui":
            return run_gui()
    except (FileNotFoundError, ValueError, InterruptedError, OSError,
            RuntimeError, NotImplementedError,
            zipfile.BadZipFile, tarfile.TarError, EOFError) as exc:
        # RuntimeError 多为加密包密码不对，NotImplementedError 为不支持的
        # 压缩方法：都给一句人话报错退出，不抛 traceback 崩溃
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


