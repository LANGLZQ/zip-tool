import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zip_tool import (  # noqa: E402
    compress,
    extract,
    inspect_archive,
    join_parts,
    list_contents,
    safety_report,
    sha256_file,
    smart_extract,
    split_file,
    test_archive,
)


class ZipToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "hello.txt").write_text("你好，主人", encoding="utf-8")
        folder = self.base / "folder"
        folder.mkdir()
        (folder / "a.txt").write_text("A", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_zip_roundtrip(self):
        archive = compress(self.base / "out.zip", [self.base / "hello.txt", self.base / "folder"])
        self.assertIn("hello.txt", list_contents(archive))
        self.assertIn("folder/a.txt", list_contents(archive))
        out = extract(archive, self.base / "unzipped")
        self.assertEqual((out / "hello.txt").read_text(encoding="utf-8"), "你好，主人")

    def test_tar_gz_roundtrip(self):
        archive = compress(self.base / "out.tar.gz", [self.base / "hello.txt"])
        out = extract(archive, self.base / "untarred")
        self.assertEqual((out / "hello.txt").read_text(encoding="utf-8"), "你好，主人")

    def test_smart_extract_creates_folder_for_many_tops(self):
        archive = compress(
            self.base / "multi.zip",
            [self.base / "hello.txt", self.base / "folder"],
        )
        out = smart_extract(archive, self.base / "smart-out")
        self.assertEqual(out.name, "multi")
        self.assertTrue((out / "hello.txt").exists())

    def test_info_test_hash(self):
        archive = compress(self.base / "out.zip", [self.base / "hello.txt"])
        entries = inspect_archive(archive)
        self.assertEqual(entries[0].name, "hello.txt")
        self.assertTrue(test_archive(archive))
        self.assertEqual(safety_report(archive), [])
        self.assertEqual(len(sha256_file(archive)), 64)

    def test_split_and_join(self):
        big = self.base / "big.bin"
        big.write_bytes(b"x" * 3000)
        parts = split_file(big, 0.001)  # 约 1KB 一卷
        self.assertGreaterEqual(len(parts), 2)
        joined = join_parts(parts[0], self.base / "joined.bin")
        self.assertEqual(joined.read_bytes(), big.read_bytes())

    def test_path_traversal_blocked(self):
        evil = self.base / "evil.zip"
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../evil.txt", "bad")
        with self.assertRaises(ValueError):
            extract(evil, self.base / "safe")


if __name__ == "__main__":
    unittest.main()


class V3Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "hello.txt").write_text("你好 v3", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_preview(self):
        from zip_tool import preview_entry
        archive = compress(self.base / "out.zip", [self.base / "hello.txt"])
        self.assertIn("你好 v3", preview_entry(archive, "hello.txt"))

    def test_7z_and_aes_password(self):
        try:
            import py7zr  # noqa: F401
            import pyzipper  # noqa: F401
        except ImportError:
            self.skipTest("未安装 py7zr/pyzipper")
        seven = compress(self.base / "out.7z", [self.base / "hello.txt"], password="secret123")
        self.assertIn("hello.txt", list_contents(seven))
        out = extract(seven, self.base / "seven-out", password="secret123")
        self.assertEqual((out / "hello.txt").read_text(encoding="utf-8"), "你好 v3")

        aes = compress(self.base / "aes.zip", [self.base / "hello.txt"], password="secret123")
        out2 = extract(aes, self.base / "aes-out", password="secret123")
        self.assertEqual((out2 / "hello.txt").read_text(encoding="utf-8"), "你好 v3")


class V4Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "a.txt").write_text("A", encoding="utf-8")
        (self.base / "b.txt").write_text("B", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_progress_and_cancel(self):
        import threading
        seen = []
        archive = compress(
            self.base / "out.zip",
            [self.base / "a.txt", self.base / "b.txt"],
            progress=lambda d, t, n: seen.append((d, t)),
        )
        self.assertEqual(seen[-1], (2, 2))
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(InterruptedError):
            extract(archive, self.base / "out", cancel_event=cancelled)

    def test_image_info_and_context_menu(self):
        from zip_tool import image_info, write_context_menu
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + (640).to_bytes(4, "big") + (480).to_bytes(4, "big")
        self.assertIn("640x480", image_info(png))
        reg = write_context_menu(self.base, platform="windows")
        self.assertTrue(reg.exists())
        desktop = write_context_menu(self.base, platform="linux")
        self.assertTrue(desktop.exists())


class V5Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        for i in range(6):
            (self.base / f"f{i}.txt").write_text(f"内容{i} " * 2000, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_parallel_zip_roundtrip_and_cancel(self):
        import threading
        inputs = sorted(self.base.glob("f*.txt"))
        archive = compress(self.base / "par.zip", inputs, workers=4)
        self.assertTrue(test_archive(archive))
        out = extract(archive, self.base / "par-out")
        self.assertEqual((out / "f3.txt").read_text(encoding="utf-8"), "内容3 " * 2000)
        cancelled = threading.Event(); cancelled.set()
        with self.assertRaises(InterruptedError):
            compress(self.base / "no.zip", inputs, workers=4, cancel_event=cancelled)
        self.assertFalse((self.base / "no.zip").exists())

    def test_single_file_formats(self):
        src = self.base / "f0.txt"
        for suffix in (".gz", ".bz2", ".xz"):
            archive = compress(self.base / f"f0.txt{suffix}", [src])
            self.assertEqual(list_contents(archive), ["f0.txt"])
            self.assertTrue(test_archive(archive))
            out = extract(archive, self.base / f"out{suffix}")
            self.assertEqual((out / "f0.txt").read_bytes(), src.read_bytes())
        with self.assertRaises(ValueError):
            compress(self.base / "multi.gz", [src, self.base / "f1.txt"])

    def test_zstd_optional(self):
        try:
            import zstandard  # noqa: F401
        except ImportError:
            with self.assertRaises(ValueError):
                compress(self.base / "f0.txt.zst", [self.base / "f0.txt"])
            return
        archive = compress(self.base / "f0.txt.zst", [self.base / "f0.txt"])
        out = extract(archive, self.base / "zst-out")
        self.assertEqual((out / "f0.txt").read_bytes(), (self.base / "f0.txt").read_bytes())

    def test_convert(self):
        from zip_tool import convert_archive
        archive = compress(self.base / "a.zip", [self.base / "f0.txt", self.base / "f1.txt"])
        converted = convert_archive(archive, self.base / "a.tar.gz")
        self.assertEqual(sorted(list_contents(converted)), ["f0.txt", "f1.txt"])
        back = convert_archive(converted, self.base / "back.zip")
        self.assertTrue(test_archive(back))
        single = convert_archive(
            compress(self.base / "one.zip", [self.base / "f0.txt"]),
            self.base / "f0.txt.xz")
        self.assertEqual(list_contents(single), ["f0.txt"])

    def test_zip_add_remove(self):
        from zip_tool import zip_add, zip_remove
        archive = compress(self.base / "edit.zip", [self.base / "f0.txt"])
        zip_add(archive, [self.base / "f1.txt"])
        self.assertEqual(sorted(list_contents(archive)), ["f0.txt", "f1.txt"])
        (self.base / "f0.txt").write_text("新内容", encoding="utf-8")
        zip_add(archive, [self.base / "f0.txt"])  # 同名覆盖
        out = extract(archive, self.base / "edit-out")
        self.assertEqual((out / "f0.txt").read_text(encoding="utf-8"), "新内容")
        zip_remove(archive, ["f1.txt"])
        self.assertEqual(list_contents(archive), ["f0.txt"])
        with self.assertRaises(ValueError):
            zip_remove(archive, ["不存在.txt"])

    def test_gbk_name_repair(self):
        from zip_tool import preview_entry
        name = "中文文件.txt"
        raw = name.encode("gbk")
        placeholder = "X" * len(raw)
        archive = self.base / "gbk.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(placeholder, "乱码修复成功")
        archive.write_bytes(archive.read_bytes().replace(placeholder.encode(), raw))
        self.assertEqual(list_contents(archive), [name])
        self.assertIn("乱码修复成功", preview_entry(archive, name))
        out = extract(archive, self.base / "gbk-out")
        self.assertEqual((out / name).read_text(encoding="utf-8"), "乱码修复成功")

    def test_gui_themes_exist(self):
        from zipcore.gui import THEMES
        self.assertIn("dark", THEMES)
        self.assertNotEqual(THEMES["dark"]["bg"], THEMES["light"]["bg"])


class V51Test(unittest.TestCase):
    """v5.1：zip 抢救、批量解压、Brotli、链接条目安全审计。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "a.txt").write_text("甲" * 500, encoding="utf-8")
        (self.base / "b.txt").write_text("乙" * 500, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _truncate_central(self, archive: Path) -> Path:
        data = archive.read_bytes()
        broken = self.base / ("broken-" + archive.name)
        broken.write_bytes(data[:data.index(b"PK\x01\x02")])
        return broken

    # --- ZIP 修复/抢救（学 Bandizip Pro） ---
    def test_repair_truncated_central_directory(self):
        from zip_tool import repair_zip
        archive = compress(self.base / "multi.zip",
                           [self.base / "a.txt", self.base / "b.txt"], workers=1)
        broken = self._truncate_central(archive)
        with self.assertRaises(zipfile.BadZipFile):
            list_contents(broken)
        result = repair_zip(broken, self.base / "fixed.zip")
        self.assertEqual((result.rescued, result.skipped), (2, 0))
        self.assertTrue(test_archive(result.output))
        out = extract(result.output, self.base / "fixed-out")
        self.assertEqual((out / "a.txt").read_text(encoding="utf-8"), "甲" * 500)

    def test_repair_skips_corrupt_and_traversal_entries(self):
        from zip_tool import repair_zip
        archive = self.base / "mixed.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("good.txt", "GOOD-CONTENT")
            zf.writestr("../evil.txt", "EVIL")
            zf.writestr("bad.txt", "BAD-CONTENT!")
            zf.writestr("good2.txt", "GOOD2")
        data = bytearray(archive.read_bytes())
        data[data.index(b"BAD-CONTENT!")] ^= 0xFF  # 弄坏一个条目，CRC 对不上
        archive.write_bytes(bytes(data))
        broken = self._truncate_central(archive)
        result = repair_zip(broken, self.base / "fixed.zip")
        self.assertEqual(result.rescued, 2)
        self.assertEqual(result.skipped, 2)  # 穿越条目 + 损坏条目
        self.assertEqual(sorted(result.names), ["good.txt", "good2.txt"])
        out = extract(result.output, self.base / "fixed-out")
        self.assertFalse((self.base / "evil.txt").exists())
        self.assertEqual((out / "good.txt").read_text(), "GOOD-CONTENT")

    def test_repair_data_descriptor_and_garbage(self):
        import io
        from zip_tool import repair_zip

        class Unseekable(io.RawIOBase):
            def __init__(self):
                self.buf = io.BytesIO()

            def writable(self):
                return True

            def write(self, data):
                return self.buf.write(data)

        stream = Unseekable()  # 不可 seek -> zipfile 写数据描述符、本地头大小为 0
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("streamed.txt", "流式内容" * 100)
        raw = stream.buf.getvalue()
        broken = self.base / "streamed-broken.zip"
        broken.write_bytes(raw[:raw.index(b"PK\x01\x02")])
        result = repair_zip(broken, self.base / "streamed-fixed.zip")
        self.assertEqual(result.names, ["streamed.txt"])
        out = extract(result.output, self.base / "streamed-out")
        self.assertEqual((out / "streamed.txt").read_text(encoding="utf-8"),
                         "流式内容" * 100)

        garbage = self.base / "garbage.zip"
        garbage.write_bytes(b"this is not a zip at all")
        result = repair_zip(garbage, self.base / "empty.zip")
        self.assertEqual(result.rescued, 0)
        self.assertEqual(list_contents(result.output), [])  # 合法空 zip
        with self.assertRaises(ValueError):
            repair_zip(garbage, garbage)  # 不能覆盖源文件

    def test_repair_cli(self):
        from zipcore.cli import main as cli_main
        archive = compress(self.base / "one.zip", [self.base / "a.txt"], workers=1)
        broken = self._truncate_central(archive)
        self.assertEqual(cli_main(["repair", str(broken),
                                   str(self.base / "fixed.zip")]), 0)
        garbage = self.base / "g.zip"
        garbage.write_bytes(b"junk")
        self.assertEqual(cli_main(["repair", str(garbage),
                                   str(self.base / "g-fixed.zip")]), 1)

    # --- 批量解压（学 PeaZip） ---
    def test_batch_extract_mixed_success_failure(self):
        from zip_tool import batch_extract
        multi = compress(self.base / "multi.zip",
                         [self.base / "a.txt", self.base / "b.txt"], workers=1)
        folder = self.base / "pkg"
        folder.mkdir()
        (folder / "inside.txt").write_text("in", encoding="utf-8")
        single_top = compress(self.base / "pkg.zip", [folder], workers=1)
        corrupt = self.base / "corrupt.zip"
        corrupt.write_bytes(b"not a zip")
        results = batch_extract(
            [multi, corrupt, single_top, self.base / "missing.zip"],
            self.base / "batch-out")
        self.assertEqual([r.ok for r in results], [True, False, True, False])
        self.assertTrue((self.base / "batch-out/multi/a.txt").exists())
        # 顶层文件夹与子目录同名时不套娃
        self.assertTrue((self.base / "batch-out/pkg/inside.txt").exists())
        self.assertFalse((self.base / "batch-out/pkg/pkg").exists())
        self.assertTrue(all(r.error for r in results if not r.ok))

    def test_batch_extract_same_stem_and_cli_exit_code(self):
        from zipcore.cli import main as cli_main
        zip_pkg = compress(self.base / "same.zip", [self.base / "a.txt"], workers=1)
        tar_pkg = compress(self.base / "same.tar.gz", [self.base / "b.txt"])
        out = self.base / "batch-out"
        self.assertEqual(cli_main(["batch-extract", str(out),
                                   str(zip_pkg), str(tar_pkg)]), 0)
        self.assertTrue((out / "same/a.txt").exists())
        self.assertTrue((out / "same-2/b.txt").exists())  # 同名冲突自动改名
        corrupt = self.base / "bad.zip"
        corrupt.write_bytes(b"junk")
        self.assertEqual(cli_main(["batch-extract", str(self.base / "o2"),
                                   str(zip_pkg), str(corrupt)]), 1)

    # --- Brotli 单文件（学 NanaZip/PeaZip） ---
    def test_brotli_roundtrip(self):
        try:
            import brotli  # noqa: F401
        except ImportError:
            with self.assertRaises(ValueError) as ctx:
                compress(self.base / "a.txt.br", [self.base / "a.txt"])
            self.assertIn("pip install brotli", str(ctx.exception))
            self.assertFalse((self.base / "a.txt.br").exists())
            return
        archive = compress(self.base / "a.txt.br", [self.base / "a.txt"])
        self.assertEqual(list_contents(archive), ["a.txt"])
        self.assertTrue(test_archive(archive))
        self.assertEqual(safety_report(archive), [])
        out = extract(archive, self.base / "br-out")
        self.assertEqual((out / "a.txt").read_bytes(),
                         (self.base / "a.txt").read_bytes())
        with self.assertRaises(ValueError):
            compress(self.base / "multi.br", [self.base / "a.txt", self.base / "b.txt"])
        # 批量解压 .br：内层文件与子目录同名也不能套错
        from zip_tool import batch_extract
        results = batch_extract([archive], self.base / "br-batch")
        self.assertTrue(results[0].ok)
        self.assertTrue((self.base / "br-batch/a.txt/a.txt").is_file())

    def test_brotli_missing_dependency_message(self):
        from unittest import mock
        with mock.patch.dict(sys.modules, {"brotli": None}):
            with self.assertRaises(ValueError) as ctx:
                compress(self.base / "a.txt.br", [self.base / "a.txt"])
            self.assertIn("pip install brotli", str(ctx.exception))
            self.assertFalse((self.base / "a.txt.br").exists())  # 不留空文件
            fake = self.base / "fake.txt.br"
            fake.write_bytes(b"whatever")
            with self.assertRaises(ValueError) as ctx:
                list_contents(fake)
            self.assertIn("pip install brotli", str(ctx.exception))

    def test_brotli_corrupt_data(self):
        try:
            import brotli  # noqa: F401
        except ImportError:
            self.skipTest("未安装 brotli")
        archive = compress(self.base / "a.txt.br", [self.base / "a.txt"])
        archive.write_bytes(archive.read_bytes()[:5])  # 截断
        self.assertFalse(test_archive(archive))

    # --- 安全审计：链接条目逃逸 ---
    def test_zip_symlink_entry_blocked(self):
        evil = self.base / "link.zip"
        with zipfile.ZipFile(evil, "w") as zf:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            zf.writestr(info, str(self.base))
            zf.writestr("link/evil.txt", "bad")
        self.assertTrue(any("链接" in p for p in safety_report(evil)))
        with self.assertRaises(ValueError):
            extract(evil, self.base / "safe")
        self.assertFalse((self.base / "evil.txt").exists())
        self.assertFalse((self.base / "safe/link").is_symlink())

    def test_tar_symlink_and_hardlink_blocked(self):
        import io
        import tarfile
        for name, link_type in (("sym.tar", tarfile.SYMTYPE),
                                ("hard.tar", tarfile.LNKTYPE)):
            evil = self.base / name
            with tarfile.open(evil, "w") as tf:
                info = tarfile.TarInfo("link")
                info.type = link_type
                info.linkname = "../../outside"
                tf.addfile(info)
                payload = b"bad"
                file_info = tarfile.TarInfo("link/evil.txt")
                file_info.size = len(payload)
                tf.addfile(file_info, io.BytesIO(payload))
            self.assertTrue(any("链接" in p for p in safety_report(evil)), name)
            with self.assertRaises(ValueError):
                extract(evil, self.base / ("safe-" + name))
        self.assertFalse((self.base / "outside").exists())

    def test_backslash_traversal_and_existing_symlink_blocked(self):
        evil = self.base / "backslash.zip"
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("..\\evil.txt", "bad")
        with self.assertRaises(ValueError):
            extract(evil, self.base / "safe1")

        outside = self.base / "outside"
        outside.mkdir()
        out_dir = self.base / "safe2"
        out_dir.mkdir()
        try:
            (out_dir / "link").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("当前环境不能创建符号链接")
        sneaky = self.base / "sneaky.zip"
        with zipfile.ZipFile(sneaky, "w") as zf:
            zf.writestr("link/evil.txt", "bad")
        with self.assertRaises(ValueError):
            extract(sneaky, out_dir)
        self.assertFalse((outside / "evil.txt").exists())

    def test_version_530(self):
        from zip_tool import VERSION
        self.assertEqual(VERSION, "5.5.0")


class V52Test(unittest.TestCase):
    """v5.2：包内图片预览、批量图片转换/压缩、GUI 新按钮入口。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("未安装 Pillow")
        self.Image = Image
        # 一张带透明通道的 PNG、一张 JPG、一个文本文件
        Image.new("RGBA", (120, 80), (255, 0, 0, 128)).save(self.base / "red.png")
        Image.new("RGB", (200, 100), (0, 128, 255)).save(
            self.base / "blue.jpg", quality=92)
        (self.base / "note.txt").write_text("不是图片", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _make_archive(self, name="pics.zip"):
        folder = self.base / "album"
        folder.mkdir(exist_ok=True)
        self.Image.new("RGB", (64, 48), (0, 255, 0)).save(folder / "green.bmp")
        self.Image.new("RGB", (50, 50), (255, 255, 0)).save(folder / "yellow.webp")
        return compress(self.base / name,
                        [self.base / "red.png", self.base / "blue.jpg",
                         self.base / "note.txt", folder], workers=1)

    # --- 包内图片预览（学 HoneyView/Bandizip） ---
    def test_list_archive_images_zip_and_tar(self):
        from zip_tool import list_archive_images
        for name in ("pics.zip", "pics.tar.gz"):
            archive = self._make_archive(name)
            images = {i.name: i for i in list_archive_images(archive)}
            self.assertEqual(
                sorted(images),
                ["album/green.bmp", "album/yellow.webp", "blue.jpg", "red.png"],
                name)
            self.assertEqual((images["red.png"].format, images["red.png"].width,
                              images["red.png"].height), ("PNG", 120, 80))
            self.assertEqual((images["blue.jpg"].width,
                              images["blue.jpg"].height), (200, 100))
            self.assertEqual(images["album/green.bmp"].format, "BMP")
            self.assertEqual(images["album/yellow.webp"].format, "WebP")
            self.assertGreater(images["red.png"].size, 0)

    def test_extract_archive_images_and_cli(self):
        from zip_tool import extract_archive_image, extract_archive_images
        from zipcore.cli import main as cli_main
        archive = self._make_archive()
        out = self.base / "extracted"
        (out).mkdir()
        (out / "red.png").write_bytes("已有文件不能被覆盖".encode("utf-8"))
        results = extract_archive_images(archive, out)
        self.assertTrue(all(r.ok for r in results))
        self.assertEqual((out / "red.png").read_bytes(), "已有文件不能被覆盖".encode("utf-8"))
        self.assertTrue((out / "red-2.png").exists())  # 同名自动改名
        self.assertTrue((out / "green.bmp").exists())  # 平铺提取
        single = extract_archive_image(archive, "blue.jpg",
                                       self.base / "one/blue.jpg")
        self.assertEqual(single.read_bytes(),
                         (self.base / "blue.jpg").read_bytes())
        with self.assertRaises(ValueError):
            extract_archive_image(archive, "note.txt", self.base / "x.txt")
        self.assertEqual(cli_main(["images", str(archive)]), 0)
        cli_out = self.base / "cli-extracted"
        self.assertEqual(cli_main(["images", str(archive),
                                   "--extract-dir", str(cli_out)]), 0)
        self.assertEqual(len(list(cli_out.iterdir())), 4)
        empty = compress(self.base / "empty.zip", [self.base / "note.txt"],
                         workers=1)
        self.assertEqual(cli_main(["images", str(empty)]), 0)  # 没图不报错

    def test_image_dimensions_formats_and_preview_cap(self):
        import io
        from zip_tool import image_dimensions, preview_entry
        for fmt, size in (("PNG", (33, 17)), ("JPEG", (40, 30)),
                          ("GIF", (21, 9)), ("BMP", (18, 12)),
                          ("WEBP", (44, 22)), ("TIFF", (26, 14))):
            buf = io.BytesIO()
            self.Image.new("RGB", size, (1, 2, 3)).save(buf, format=fmt)
            found = image_dimensions(buf.getvalue())
            self.assertIsNotNone(found, fmt)
            self.assertEqual(found[1:], size, fmt)
        self.assertIsNone(image_dimensions(b"not an image at all"))
        # 预览大文本只读文件头：返回长度受 limit 约束，不整文件读入
        big = self.base / "big.txt"
        big.write_text("字" * 100000, encoding="utf-8")
        archive = compress(self.base / "big.zip", [big], workers=1)
        self.assertEqual(len(preview_entry(archive, "big.txt", limit=100)), 100)
        archive = self._make_archive()
        self.assertIn("120x80", preview_entry(archive, "red.png"))

    # --- 批量图片转换/压缩（学 HoneyView/ImageGlass） ---
    def test_batch_convert_formats_resize_and_alpha(self):
        from zip_tool import batch_convert_images, describe_image_file
        out = self.base / "converted"
        results = batch_convert_images(
            [self.base / "red.png", self.base / "blue.jpg"], out,
            fmt="webp", quality=80, max_width=60)
        self.assertTrue(all(r.ok for r in results))
        for result in results:  # 只缩小：宽压到 60，高按比例
            self.assertEqual(result.width, 60)
            info = describe_image_file(result.output)
            self.assertEqual((info.format, info.width), ("WebP", 60))
        # 透明 PNG -> JPG：白底合成，不报错
        jpg_out = self.base / "jpg-out"
        results = batch_convert_images([self.base / "red.png"], jpg_out,
                                       fmt="jpg", quality=90)
        self.assertTrue(results[0].ok)
        self.assertEqual(describe_image_file(results[0].output).mode, "RGB")
        # scale 缩放 + bmp 输出
        bmp_out = self.base / "bmp-out"
        results = batch_convert_images([self.base / "blue.jpg"], bmp_out,
                                       fmt="bmp", scale=50)
        self.assertEqual((results[0].width, results[0].height), (100, 50))
        # 同目录同格式转换绝不覆盖原图
        before = (self.base / "red.png").read_bytes()
        results = batch_convert_images([self.base / "red.png"], self.base,
                                       fmt="png")
        self.assertTrue(results[0].ok)
        self.assertNotEqual(results[0].output.name, "red.png")
        self.assertEqual((self.base / "red.png").read_bytes(), before)

    def test_batch_convert_folder_failures_and_cli(self):
        from zipcore.cli import main as cli_main
        folder = self.base / "photos"
        (folder / "sub").mkdir(parents=True)
        self.Image.new("RGB", (30, 30)).save(folder / "a.png")
        self.Image.new("RGB", (30, 30)).save(folder / "sub" / "b.jpg")
        (folder / "broken.png").write_bytes(b"junk not png")
        out = self.base / "batch-out"
        self.assertEqual(cli_main(["image-convert", str(out), str(folder),
                                   "--format", "webp", "--quality", "70"]), 1)
        self.assertTrue((out / "a.webp").exists())       # 坏图不中断其余
        self.assertTrue((out / "b.webp").exists())       # 递归收集子文件夹
        self.assertEqual(cli_main(["image-info", str(self.base / "red.png")]), 0)
        self.assertEqual(cli_main(["image-info", str(self.base / "note.txt")]), 1)
        self.assertEqual(cli_main(["img-convert", str(self.base / "o2"),
                                   str(self.base / "red.png")]), 0)  # 别名可用

    def test_convert_validation_and_missing_pillow(self):
        from unittest import mock
        from zip_tool import (MissingDependencyError, batch_convert_images,
                              convert_image, list_archive_images)
        with self.assertRaises(ValueError):
            convert_image(self.base / "red.png", self.base / "red.png")
        with self.assertRaises(ValueError):
            convert_image(self.base / "red.png", self.base / "x.webp",
                          quality=0)
        with self.assertRaises(ValueError):
            batch_convert_images([self.base / "red.png"], self.base / "o",
                                 fmt="xyz")
        archive = self._make_archive()
        with mock.patch.dict(sys.modules, {"PIL": None, "PIL.Image": None,
                                           "PIL.ImageOps": None}):
            with self.assertRaises(MissingDependencyError) as ctx:
                batch_convert_images([self.base / "red.png"],
                                     self.base / "o3", fmt="webp")
            self.assertIn("pip install Pillow", str(ctx.exception))
            # 没 Pillow 也能列包内图片尺寸（标准库解析文件头）
            self.assertEqual(len(list_archive_images(archive)), 4)

    def test_gui_button_groups_and_themes(self):
        from zipcore.gui import BUTTON_GROUPS, THEMES
        labels = [label for _group, group in BUTTON_GROUPS for label in group]
        for expected in ("ZIP 修复抢救", "批量解压", "包内图片预览",
                         "批量图片转换/压缩", "压缩文件", "智能解压"):
            self.assertIn(expected, labels)
        self.assertEqual(set(THEMES["light"]), set(THEMES["dark"]))

    def test_safety_report_with_precomputed_entries(self):
        archive = self._make_archive()
        entries = inspect_archive(archive)
        self.assertEqual(safety_report(archive, entries=entries),
                         safety_report(archive))


class V53Test(unittest.TestCase):
    """v5.3：文件管理器浏览、剪贴板粘贴压缩、压缩包注释、压缩密码箱。

    学 7-Zip/PeaZip 双栏浏览、WinRAR 粘贴文件、Bandizip/PeaZip 注释、
    Bandizip Pro/PeaZip 密码管理。截图/桌面宠物不契合，不做。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "a.txt").write_text("A", encoding="utf-8")
        (self.base / "b.log").write_text("loglog", encoding="utf-8")
        (self.base / ".hidden").write_text("h", encoding="utf-8")
        folder = self.base / "docs"
        folder.mkdir()
        (folder / "c.txt").write_text("C", encoding="utf-8")
        (folder / "d.txt").write_text("D", encoding="utf-8")
        self.archive = compress(
            self.base / "pack.zip",
            [self.base / "a.txt", self.base / "b.log", folder], workers=1)

    def tearDown(self):
        self.tmp.cleanup()

    # --- 文件管理器式浏览 + 选中压缩/解压 ---
    def test_browse_directory_filter_sort_hidden(self):
        from zip_tool import browse_directory, format_size, is_archive_path
        entries = browse_directory(self.base)
        names = [e.name for e in entries]
        self.assertEqual(names[0], "docs")          # 文件夹排前面
        self.assertNotIn(".hidden", names)          # 默认不显示隐藏
        self.assertIn(".hidden", [e.name for e in
                                  browse_directory(self.base,
                                                   show_hidden=True)])
        pack = next(e for e in entries if e.name == "pack.zip")
        self.assertTrue(pack.is_archive)
        self.assertTrue(is_archive_path(pack.path))
        self.assertGreater(pack.size, 0)
        filtered = browse_directory(self.base, filter_text="TXT")
        self.assertEqual([e.name for e in filtered], ["a.txt"])
        by_size = browse_directory(self.base, sort="size")
        self.assertEqual(by_size[0].name, "docs")
        self.assertEqual(format_size(1536), "1.5 KB")
        with self.assertRaises(FileNotFoundError):
            browse_directory(self.base / "不存在")
        with self.assertRaises(ValueError):
            browse_directory(self.base / "a.txt")
        with self.assertRaises(ValueError):
            browse_directory(self.base, sort="乱排")

    def test_extract_selected_file_folder_and_safety(self):
        from zip_tool import extract_selected
        out = self.base / "sel"
        written = extract_selected(self.archive, ["a.txt", "docs"], out)
        self.assertEqual(sorted(p.name for p in written),
                         ["a.txt", "c.txt", "d.txt"])  # 选文件夹带全部
        self.assertEqual((out / "docs/c.txt").read_text(encoding="utf-8"),
                         "C")
        self.assertFalse((out / "b.log").exists())      # 没选的不解
        with self.assertRaises(ValueError):
            extract_selected(self.archive, ["不存在.txt"], self.base / "x")
        with self.assertRaises(ValueError):
            extract_selected(self.archive, [], self.base / "x")
        # tar 也能选中解压；穿越条目拒绝
        tar = compress(self.base / "pack.tar.gz",
                       [self.base / "a.txt", self.base / "b.log"], workers=1)
        written = extract_selected(tar, ["b.log"], self.base / "sel-tar")
        self.assertEqual([p.name for p in written], ["b.log"])
        evil = self.base / "evil.zip"
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../evil.txt", "bad")
        with self.assertRaises(ValueError):
            extract_selected(evil, ["../evil.txt"], self.base / "sel-evil")
        self.assertFalse((self.base / "evil.txt").exists())

    # --- 剪贴板文件列表粘贴压缩 ---
    def test_parse_clipboard_forms(self):
        from zip_tool import parse_clipboard_file_list
        text = ("copy\n"
                f"file://{self.base}/a.txt\n"
                f'"{self.base}/b.log"\n'
                f"{self.base}/a.txt\n"          # 重复去重
                "# 注释行\n\n")
        paths = parse_clipboard_file_list(text)
        self.assertEqual(paths, [self.base / "a.txt", self.base / "b.log"])
        spaced = parse_clipboard_file_list(
            "file:///tmp/%E4%B8%AD%E6%96%87%20a.txt")
        self.assertEqual(spaced[0].as_posix(), "/tmp/中文 a.txt")
        win = parse_clipboard_file_list("file:///C:/Users/x/a.txt")
        self.assertEqual(win[0].as_posix(), "C:/Users/x/a.txt")
        # Windows 各种 file URI 形态 + 纯路径混写，同一文件只留一份
        # （CI 失败形态：file://C:\... 曾解析出 //C:/... 重复项）
        win_forms = parse_clipboard_file_list(
            "file://C:\\Users\\x\\a.txt\n"
            "file://C:/Users/x/a.txt\n"
            "file:///C:/Users/x/a.txt\n"
            "file://localhost/C:/Users/x/a.txt\n"
            "C:\\Users\\x\\a.txt\n"
            "c:/users/X/A.TXT\n"
            "file://server/share/b.txt\n"
            "\\\\server\\share\\b.txt\n")
        self.assertEqual([p.as_posix() for p in win_forms],
                         ["C:/Users/x/a.txt", "//server/share/b.txt"])
        as_json = parse_clipboard_file_list('["/tmp/x.txt", "/tmp/y.txt"]')
        self.assertEqual([p.as_posix() for p in as_json],
                         ["/tmp/x.txt", "/tmp/y.txt"])
        self.assertEqual(parse_clipboard_file_list(""), [])
        self.assertEqual(parse_clipboard_file_list("cut\n"), [])

    def test_clipboard_compress_and_cli_simulation(self):
        from zip_tool import compress_clipboard_files
        from zipcore.cli import main as cli_main
        out = self.base / "clip.zip"
        result = compress_clipboard_files(
            out, paths=[self.base / "a.txt", self.base / "不存在.txt",
                        self.base / "docs"])
        self.assertEqual(len(result.used), 2)
        self.assertEqual(len(result.missing), 1)   # 不存在的跳过并报告
        self.assertEqual(sorted(list_contents(out)),
                         ["a.txt", "docs/c.txt", "docs/d.txt"])
        with self.assertRaises(ValueError):        # 全不存在：报错不留空包
            compress_clipboard_files(self.base / "empty.zip",
                                     paths=[self.base / "不存在.txt"])
        self.assertFalse((self.base / "empty.zip").exists())
        # CLI 模拟剪贴板：--list-file（uri-list 形态）
        list_file = self.base / "clip.txt"
        list_file.write_text(f"file://{self.base}/a.txt\n"
                             f"{self.base}/b.log\n", encoding="utf-8")
        self.assertEqual(cli_main(["clipboard-list",
                                   "--list-file", str(list_file)]), 0)
        cli_out = self.base / "clip-cli.zip"
        self.assertEqual(cli_main(["clipboard-compress", str(cli_out),
                                   "--list-file", str(list_file),
                                   "--comment", "剪贴板来的"]), 0)
        from zip_tool import get_archive_comment
        self.assertEqual(get_archive_comment(cli_out), "剪贴板来的")

    # --- 压缩包注释 / 笔记 ---
    def test_archive_and_entry_comment(self):
        from zip_tool import (get_archive_comment, get_entry_comment,
                              set_archive_comment, set_entry_comment,
                              zip_add)
        from zipcore.cli import main as cli_main
        self.assertEqual(get_archive_comment(self.archive), "")
        set_archive_comment(self.archive, "这是笔记：2026 备份\n第二行")
        self.assertEqual(get_archive_comment(self.archive),
                         "这是笔记：2026 备份\n第二行")
        # 压缩时直接带注释；非 zip 带注释明确报错
        noted = compress(self.base / "noted.zip", [self.base / "a.txt"],
                         workers=1, comment="压缩时写的")
        self.assertEqual(get_archive_comment(noted), "压缩时写的")
        with self.assertRaises(ValueError):
            compress(self.base / "noted.tar.gz", [self.base / "a.txt"],
                     comment="tar 没注释字段")
        # 条目注释 + 包内编辑不丢注释
        set_entry_comment(self.archive, "a.txt", "重要文件")
        self.assertEqual(get_entry_comment(self.archive, "a.txt"), "重要文件")
        zip_add(self.archive, [self.base / "b.log"])
        self.assertEqual(get_archive_comment(self.archive),
                         "这是笔记：2026 备份\n第二行")
        self.assertEqual(get_entry_comment(self.archive, "a.txt"), "重要文件")
        # 超长报错不截断；清除；不存在条目报错
        with self.assertRaises(ValueError):
            set_archive_comment(self.archive, "字" * 30000)
        set_archive_comment(self.archive, "")
        self.assertEqual(get_archive_comment(self.archive), "")
        with self.assertRaises(ValueError):
            set_entry_comment(self.archive, "没有.txt", "x")
        with self.assertRaises(ValueError):
            get_archive_comment(self.base / "pack.tar.gz"
                                if (self.base / "pack.tar.gz").exists()
                                else compress(self.base / "p.tar.gz",
                                              [self.base / "a.txt"]))
        # CLI 读写
        self.assertEqual(cli_main(["comment", str(self.archive),
                                   "--set", "CLI 注释"]), 0)
        self.assertEqual(get_archive_comment(self.archive), "CLI 注释")
        self.assertEqual(cli_main(["comment", str(self.archive)]), 0)
        self.assertEqual(cli_main(["comment", str(self.archive),
                                   "--entry", "a.txt",
                                   "--set", "条目 CLI"]), 0)
        self.assertEqual(get_entry_comment(self.archive, "a.txt"), "条目 CLI")
        self.assertEqual(cli_main(["comment", str(self.archive),
                                   "--clear"]), 0)
        self.assertEqual(get_archive_comment(self.archive), "")

    # --- 强密码 + 加密密码箱 ---
    def test_password_gen_and_vault(self):
        from zip_tool import (generate_password, password_strength,
                              vault_add, vault_get, vault_list, vault_remove)
        generated = generate_password(24)
        self.assertEqual(len(generated), 24)
        self.assertEqual(password_strength(generated), "强")
        self.assertNotEqual(generate_password(24), generate_password(24))
        with self.assertRaises(ValueError):
            generate_password(4)
        vault = self.base / "vault.json"
        names = vault_add(vault, "主密码-测试", "工作备份包", "s3cret-压缩密码",
                          iterations=1000)
        self.assertEqual(names, ["工作备份包"])
        vault_add(vault, "主密码-测试", "照片包", "photo-pw", iterations=1000)
        self.assertEqual(vault_list(vault, "主密码-测试"),
                         ["工作备份包", "照片包"])
        self.assertEqual(vault_get(vault, "主密码-测试", "工作备份包"),
                         "s3cret-压缩密码")
        raw = vault.read_text(encoding="utf-8")
        self.assertNotIn("s3cret", raw)        # 明文密码绝不落盘
        self.assertNotIn("主密码", raw)          # 主密码也不落盘
        with self.assertRaises(ValueError):    # 主密码不对
            vault_list(vault, "错的主密码")
        with self.assertRaises(ValueError):    # 名称不存在
            vault_get(vault, "主密码-测试", "没有的")
        # 篡改密文 -> 校验失败
        import json as json_module
        doc = json_module.loads(raw)
        doc["ciphertext"] = doc["ciphertext"][:-4] + "AAAA"
        vault.write_text(json_module.dumps(doc), encoding="utf-8")
        with self.assertRaises(ValueError):
            vault_list(vault, "主密码-测试")
        # 删除（重建一个干净的箱）
        vault2 = self.base / "vault2.json"
        vault_add(vault2, "m", "a包", "pw1", iterations=1000)
        vault_add(vault2, "m", "b包", "pw2", iterations=1000)
        self.assertEqual(vault_remove(vault2, "m", "a包"), ["b包"])
        with self.assertRaises(ValueError):
            vault_add(vault2, "m", "", "pw", iterations=1000)

    def test_vault_and_browse_cli(self):
        from unittest import mock
        import zipcore.cli as cli_module
        from zipcore.cli import main as cli_main
        self.assertEqual(cli_main(["browse", str(self.base)]), 0)
        self.assertEqual(cli_main(["browse", str(self.base),
                                   "--filter", "pack"]), 0)
        out = self.base / "cli-sel"
        self.assertEqual(cli_main(["extract-selected", str(self.archive),
                                   str(out), "docs/c.txt"]), 0)
        self.assertTrue((out / "docs/c.txt").exists())
        self.assertEqual(cli_main(["password-gen", "--length", "16"]), 0)
        vault = self.base / "cli-vault.json"
        answers = iter(["主密码", "主密码", "压缩密码123"])
        with mock.patch.object(cli_module.getpass, "getpass",
                               side_effect=lambda _prompt="": next(answers)):
            self.assertEqual(cli_main(["vault-add", "测试包",
                                       "--vault", str(vault)]), 0)
        with mock.patch.object(cli_module.getpass, "getpass",
                               return_value="主密码"):
            self.assertEqual(cli_main(["vault-list",
                                       "--vault", str(vault)]), 0)
            self.assertEqual(cli_main(["vault-get", "测试包",
                                       "--vault", str(vault)]), 0)
            self.assertEqual(cli_main(["vault-remove", "测试包",
                                       "--vault", str(vault)]), 0)
        # 新建时两次主密码不一致：取消且不建文件
        vault3 = self.base / "cli-vault3.json"
        answers = iter(["主密码", "不一样"])
        with mock.patch.object(cli_module.getpass, "getpass",
                               side_effect=lambda _prompt="": next(answers)):
            self.assertEqual(cli_main(["vault-add", "x包",
                                       "--vault", str(vault3)]), 1)
        self.assertFalse(vault3.exists())

    def test_gui_v53_entries_and_version(self):
        from zip_tool import VERSION
        from zipcore.gui import BUTTON_GROUPS, THEMES
        self.assertEqual(VERSION, "5.5.0")
        labels = [label for _group, group in BUTTON_GROUPS for label in group]
        for expected in ("文件管理器（双栏）", "粘贴剪贴板压缩",
                         "压缩包注释/笔记", "生成强密码", "压缩密码箱"):
            self.assertIn(expected, labels)
        groups = dict(BUTTON_GROUPS)
        self.assertIn("密码工具", groups)
        self.assertEqual(set(THEMES["light"]), set(THEMES["dark"]))


class V54Test(unittest.TestCase):
    """v5.4：重复文件/校验清单/包内搜索/分别压缩/排除与清垃圾/多哈希。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "资料"
        (self.folder / "子目录").mkdir(parents=True)
        (self.folder / "报告.txt").write_text(
            "主人，这是重要报告，关键词小狗", encoding="utf-8")
        (self.folder / "子目录" / "报告副本.txt").write_text(
            "主人，这是重要报告，关键词小狗", encoding="utf-8")
        (self.folder / "不同.txt").write_text("完全不同的内容啊", encoding="utf-8")
        (self.folder / "运行.log").write_text("log log", encoding="utf-8")
        (self.folder / ".DS_Store").write_bytes(b"junk1")
        (self.folder / "__MACOSX").mkdir()
        (self.folder / "__MACOSX" / "._报告.txt").write_bytes(b"junk22")
        (self.folder / "Thumbs.db").write_bytes(b"junk333")

    def tearDown(self):
        self.tmp.cleanup()

    def test_hash_algorithms(self):
        from zip_tool import hash_file
        import hashlib
        import zlib
        target = self.folder / "报告.txt"
        data = target.read_bytes()
        self.assertEqual(hash_file(target, "md5"),
                         hashlib.md5(data).hexdigest())
        self.assertEqual(hash_file(target, "SHA-512"),
                         hashlib.sha512(data).hexdigest())
        self.assertEqual(hash_file(target, "blake2b"),
                         hashlib.blake2b(data).hexdigest())
        self.assertEqual(hash_file(target, "crc32"),
                         f"{zlib.crc32(data) & 0xFFFFFFFF:08x}")
        self.assertEqual(hash_file(target), sha256_file(target))
        with self.assertRaises(ValueError):
            hash_file(target, "sha999")
        with self.assertRaises(ValueError):
            hash_file(self.folder)

    def test_find_duplicates(self):
        from zip_tool import find_duplicates
        groups = find_duplicates([self.folder])
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(len(group.paths), 2)
        self.assertEqual(group.wasted_bytes, group.size)
        self.assertIn("可省", group.describe())
        # min_size 过滤、坏算法报错、同一文件传两次不算重复
        self.assertEqual(find_duplicates([self.folder], min_size=10**6), [])
        same = self.folder / "报告.txt"
        self.assertEqual(find_duplicates([same, same]), [])
        with self.assertRaises(ValueError):
            find_duplicates([self.folder], algorithm="nope")
        with self.assertRaises(FileNotFoundError):
            find_duplicates([self.base / "不存在"])

    def test_checksum_manifest_roundtrip_and_tamper(self):
        from zip_tool import (create_checksum_manifest,
                              verify_checksum_manifest)
        manifest = self.base / "清单.sha256"
        entries = create_checksum_manifest(manifest, [self.folder / "报告.txt",
                                                      self.folder / "不同.txt"])
        self.assertEqual(len(entries), 2)
        text = manifest.read_text(encoding="utf-8")
        self.assertIn(" *资料/报告.txt", text)  # coreutils 兼容格式
        results = verify_checksum_manifest(manifest)
        self.assertTrue(all(r.status == "ok" for r in results))
        # 篡改一个、删掉一个：逐个报告不中断
        (self.folder / "报告.txt").write_text("被改了", encoding="utf-8")
        (self.folder / "不同.txt").unlink()
        results = verify_checksum_manifest(manifest)
        self.assertEqual({r.status for r in results},
                         {"mismatch", "missing"})
        with self.assertRaises(ValueError):
            create_checksum_manifest(self.base / "x.sha256",
                                     [self.folder], algorithm="crc32")
        empty_dir = self.base / "空"
        empty_dir.mkdir()
        with self.assertRaises(ValueError):
            create_checksum_manifest(self.base / "y.sha256", [empty_dir])
        self.assertFalse((self.base / "y.sha256").exists())

    def test_search_archive_name_and_content(self):
        from zip_tool import search_archive
        archive = compress(self.base / "包.zip", [self.folder], clean_junk=True)
        by_name = search_archive(archive, "报告")
        self.assertEqual(len(by_name.hits), 2)
        self.assertTrue(all(h.matched_in == "name" for h in by_name.hits))
        by_content = search_archive(archive, "关键词小狗", content=True)
        self.assertEqual(len(by_content.hits), 2)
        self.assertIn("关键词小狗", by_content.hits[0].snippet)
        regex_hits = search_archive(archive, r"报告.*\.txt", regex=True)
        self.assertEqual(len(regex_hits.hits), 2)
        self.assertEqual(search_archive(archive, "不存在的词").hits, [])
        with self.assertRaises(ValueError):
            search_archive(archive, "")
        with self.assertRaises(ValueError):
            search_archive(archive, "[未闭合", regex=True)
        # 超大条目跳过计数、不崩溃
        big = self.base / "big.zip"
        with zipfile.ZipFile(big, "w") as zf:
            zf.writestr("大.txt", "小狗" * 100)
            zf.writestr("二进制.bin", b"\x00\x01dog")
        limited = search_archive(big, "小狗", content=True,
                                 max_content_bytes=10)
        self.assertEqual(limited.skipped_large, 1)
        self.assertEqual(limited.skipped_binary, 1)

    def test_exclude_and_clean_junk(self):
        archive = compress(self.base / "干净.zip", [self.folder],
                           clean_junk=True, exclude=["*.log"])
        names = list_contents(archive)
        self.assertTrue(any(n.endswith("报告.txt") for n in names))
        self.assertFalse(any(".DS_Store" in n or "__MACOSX" in n
                             or "Thumbs.db" in n or n.endswith(".log")
                             for n in names))
        # tar 同样生效；排除光了明确报错不留空包
        tar = compress(self.base / "干净.tar.gz", [self.folder],
                       clean_junk=True)
        self.assertFalse(any(".DS_Store" in n
                             for n in list_contents(tar)))
        with self.assertRaises(ValueError):
            compress(self.base / "空.zip", [self.folder / "运行.log"],
                     exclude=["*.log"])
        self.assertFalse((self.base / "空.zip").exists())
        # 不加选项时行为不变（垃圾文件照常进包，不偷偷删）
        plain = compress(self.base / "原样.zip", [self.folder])
        self.assertTrue(any(".DS_Store" in n
                            for n in list_contents(plain)))

    def test_compress_separate(self):
        from zip_tool import compress_separate
        out_dir = self.base / "分别"
        results = compress_separate(
            out_dir, [self.folder / "报告.txt", self.folder / "不同.txt",
                      self.base / "不存在.txt"])
        self.assertEqual([r.ok for r in results], [True, True, False])
        self.assertTrue((out_dir / "报告.txt.zip").exists())
        self.assertEqual(list_contents(out_dir / "报告.txt.zip"),
                         ["报告.txt"])
        # 重跑不覆盖旧包，自动 -2
        again = compress_separate(out_dir, [self.folder / "报告.txt"])
        self.assertEqual(again[0].output.name, "报告.txt-2.zip")
        with self.assertRaises(ValueError):
            compress_separate(out_dir, [self.folder], fmt="rar")

    def test_v54_cli(self):
        from zipcore.cli import main as cli_main
        archive = compress(self.base / "cli.zip", [self.folder],
                           clean_junk=True, exclude=["*.log"])
        self.assertFalse(any(n.endswith(".log")
                             for n in list_contents(archive)))
        self.assertEqual(cli_main(["duplicates", str(self.folder)]), 0)
        self.assertEqual(cli_main(["search", str(archive), "关键词小狗",
                                   "--content"]), 0)
        self.assertEqual(cli_main(["search", str(archive), "没有这个词"]), 1)
        self.assertEqual(cli_main(["hash", "--algorithm", "md5",
                                   str(self.folder / "报告.txt")]), 0)
        manifest = self.base / "cli.sha256"
        self.assertEqual(cli_main(["checksum-create", str(manifest),
                                   str(self.folder / "报告.txt")]), 0)
        self.assertEqual(cli_main(["checksum-verify", str(manifest)]), 0)
        (self.folder / "报告.txt").write_text("改了", encoding="utf-8")
        self.assertEqual(cli_main(["checksum-verify", str(manifest)]), 1)
        sep = self.base / "cli-sep"
        self.assertEqual(cli_main(
            ["compress-separate", str(sep),
             str(self.folder / "不同.txt")]), 0)
        self.assertTrue((sep / "不同.txt.zip").exists())
        self.assertEqual(cli_main(["version"]), 0)

    def test_gui_v54_entries_and_version(self):
        from zip_tool import VERSION
        from zipcore.gui import BUTTON_GROUPS
        self.assertEqual(VERSION, "5.5.0")
        labels = [label for _group, group in BUTTON_GROUPS
                  for label in group]
        for expected in ("分别压缩", "包内搜索", "查找重复文件", "校验清单"):
            self.assertIn(expected, labels)
        # 每个按钮都有对应命令映射（源码核对，防点了没反应）
        gui_source = (Path(__file__).resolve().parents[1]
                      / "zipcore" / "gui.py").read_text(encoding="utf-8")
        for label in labels:
            self.assertIn(f'"{label}":', gui_source)
