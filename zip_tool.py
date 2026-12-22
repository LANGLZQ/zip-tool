#!/usr/bin/env python3
"""小狗压缩工具入口：逻辑在 zipcore 包里（core/gui/cli 分层）。"""
from zipcore.cli import main
from zipcore.core import *  # noqa: F401,F403
from zipcore.core import (VAULT_DEFAULT_PATH, VERSION, ArchiveEntry,
                          ArchiveImage, ArchiveImageExtract, BatchResult,
                          ArchiveSearchHit, ArchiveSearchResult,
                          ChecksumEntry, ClipboardCompressResult,
                          DuplicateGroup, FileEntry, SeparateResult,
                          ImageConvertResult, ImageFileInfo,
                          MissingDependencyError, RepairResult,
                          batch_convert_images, batch_extract,
                          browse_directory, compress,
                          compress_clipboard_files, compress_separate,
                          convert_archive, create_checksum_manifest,
                          find_duplicates, hash_file, search_archive,
                          verify_checksum_manifest,
                          convert_image, decode_zip_name, describe_image_file,
                          extract, extract_archive_image,
                          extract_archive_images, extract_selected,
                          format_size, generate_password, get_archive_comment,
                          get_entry_comment, image_dimensions, image_info,
                          inspect_archive, is_archive_path, join_parts,
                          list_archive_images, list_contents,
                          parse_clipboard_file_list, password_strength,
                          preview_entry, read_archive_entry,
                          read_clipboard_file_paths, repair_zip,
                          safety_report, set_archive_comment,
                          set_entry_comment, sha256_file, smart_extract,
                          split_file, test_archive, vault_add, vault_get,
                          vault_list, vault_remove, write_context_menu,
                          zip_add, zip_remove)
from zipcore.gui import run_gui

if __name__ == "__main__":
    raise SystemExit(main())
