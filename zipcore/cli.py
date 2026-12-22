"""命令行层：解析参数，调用 core/gui。"""
from __future__ import annotations

import argparse
import getpass
import sys
import tarfile
import zipfile
from pathlib import Path

from .core import (VERSION, batch_convert_images, batch_extract, compress,
                   convert_archive, describe_image_file, extract,
                   extract_archive_images, inspect_archive, join_parts,
                   list_archive_images, list_contents, preview_entry,
                   repair_zip, safety_report, sha256_file, smart_extract,
                   split_file, test_archive, write_context_menu, zip_add,
                   zip_remove)
from .gui import run_gui


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="小狗压缩工具：压缩 / 解压 / 查看")
    sub = parser.add_subparsers(dest="command", required=True)

    p_compress = sub.add_parser("compress", help="压缩文件或文件夹")
    p_compress.add_argument("output", type=Path, help="输出压缩包，如 out.zip / out.tar.gz")
    p_compress.add_argument("inputs", nargs="+", type=Path, help="要压缩的文件或文件夹")
    p_compress.add_argument("--level", type=int, default=9, help="压缩等级 0-9，默认 9")
    p_compress.add_argument("--password", nargs="?", const="__PROMPT__", help="AES 加密密码；不写值则弹窗式输入，不进命令历史")
    p_compress.add_argument("--workers", type=int, default=None, help="并行压缩线程数，默认自动，1 为串行")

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

    sub.add_parser("gui", help="打开图形界面")
    sub.add_parser("version", help="显示版本")

    args = parser.parse_args(argv)
    if getattr(args, "password", None) == "__PROMPT__":
        args.password = getpass.getpass("请输入密码（输入时不显示）：")
    try:
        if args.command == "compress":
            result = compress(args.output, args.inputs, level=args.level, password=args.password, workers=args.workers)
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


