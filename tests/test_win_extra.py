import io, sys, tempfile, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zipcore.win_extra import (check_archive_windows, doctor_report,
                               ensure_utf8_stdio, fix_zip_names,
                               normalize_codepage, windows_name_issues)
from zipcore.cli import main

def legacy_zip(path, entries, codec="gbk"):
    # 模拟旧软件：条目名按 GBK 字节存、无 UTF-8 标志（zipfile 读成 cp437 乱码）
    placeholders = {}
    with zipfile.ZipFile(path, "w") as z:
        for i, (name, data) in enumerate(entries.items()):
            raw = name.encode(codec)
            ph = (chr(65 + i) * len(raw)).encode()
            placeholders[ph] = raw
            z.writestr(ph.decode(), data)
    blob = path.read_bytes()
    for ph, raw in placeholders.items():
        blob = blob.replace(ph, raw)
    path.write_bytes(blob)

class T(unittest.TestCase):
    def test_fix_gbk_names(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); legacy_zip(d/"old.zip", {"资料/报告.txt": b"hello", "plain.txt": b"x"})
            r = fix_zip_names(d/"old.zip", d/"new.zip", "936")
            self.assertEqual(len(r.renamed), 1)
            with zipfile.ZipFile(d/"new.zip") as z:
                self.assertIn("资料/报告.txt", z.namelist())
                self.assertEqual(z.read("资料/报告.txt"), b"hello")
                info = z.getinfo("资料/报告.txt")
                self.assertTrue(info.flag_bits & 0x800)  # 已标 UTF-8
    def test_fix_shift_jis_and_bad_codepage(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); legacy_zip(d/"jp.zip", {"写真.txt": b"y"}, "shift_jis")
            fix_zip_names(d/"jp.zip", d/"out.zip", "932")
            with zipfile.ZipFile(d/"out.zip") as z: self.assertIn("写真.txt", z.namelist())
            with self.assertRaises(ValueError): normalize_codepage("不存在的编码xyz")
            with self.assertRaises(ValueError): fix_zip_names(d/"jp.zip", d/"jp.zip")
    def test_windows_issues(self):
        issues = windows_name_issues(["CON.txt", "a/b?.txt", "name. ", "Readme.txt", "README.TXT", "ok/正常.txt"])
        text = " ".join(issues)
        for kw in ("保留名", "非法字符", "结尾", "大小写冲突"): self.assertIn(kw, text)
        self.assertEqual(windows_name_issues(["正常/文件.txt"]), [])
        self.assertTrue(windows_name_issues(["x"*100 + "/f.txt"], base_dir="C:\\" + "y"*200))
    def test_check_archive_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with zipfile.ZipFile(d/"w.zip", "w") as z: z.writestr("NUL.txt", b"1")
            self.assertTrue(check_archive_windows(d/"w.zip"))
            self.assertEqual(main(["windows-check", str(d/"w.zip")]), 1)
            legacy_zip(d/"old.zip", {"中文.txt": b"z"})
            self.assertEqual(main(["fix-names", str(d/"old.zip"), str(d/"new.zip"), "--codepage", "936"]), 0)
            self.assertEqual(main(["doctor"]), 0)
            self.assertEqual(main(["version"]), 0)
    def test_doctor_and_utf8(self):
        ensure_utf8_stdio()
        self.assertEqual(sys.stdout.encoding.lower().replace("-", ""), "utf8")
        report = "\n".join(doctor_report())
        self.assertIn("Python", report); self.assertIn("无广告", report)

if __name__ == "__main__":
    unittest.main()
