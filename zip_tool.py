#!/usr/bin/env python3
"""小狗压缩工具入口：逻辑在 zipcore 包里（core/gui/cli 分层）。"""
from zipcore.cli import main
from zipcore.core import *  # noqa: F401,F403
from zipcore.core import (VERSION, ArchiveEntry, ArchiveImage,
                          ArchiveImageExtract, BatchResult, ImageConvertResult,
                          ImageFileInfo, MissingDependencyError, RepairResult,
                          batch_convert_images, batch_extract, compress,
                          convert_archive, convert_image, decode_zip_name,
                          describe_image_file, extract, extract_archive_image,
                          extract_archive_images, image_dimensions, image_info,
                          inspect_archive, join_parts, list_archive_images,
                          list_contents, preview_entry, read_archive_entry,
                          repair_zip, safety_report, sha256_file, smart_extract,
                          split_file, test_archive, write_context_menu,
                          zip_add, zip_remove)
from zipcore.gui import run_gui

if __name__ == "__main__":
    raise SystemExit(main())
