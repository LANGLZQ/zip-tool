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
