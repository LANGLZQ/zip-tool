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
