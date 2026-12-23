import tempfile, unittest, zipfile
from pathlib import Path
from zipcore.core import compare_archives, VERSION
class T(unittest.TestCase):
 def test_compare(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d)
   for name,items in [("a.zip",{"x.txt":b"hello","y.txt":b"same","z.txt":b"1234"}),("b.zip",{"x.txt":b"hello!","y.txt":b"same","w.txt":b"new","z.txt":b"abcd"})]:
    with zipfile.ZipFile(d/name,"w") as z:
     for k,v in items.items(): z.writestr(k,v)
   r=compare_archives(d/"a.zip",d/"b.zip")
   self.assertEqual(r.only_right,["w.txt"]); self.assertIn("x.txt",[c[0] for c in r.changed]); self.assertIn("z.txt",r.same)
   r2=compare_archives(d/"a.zip",d/"b.zip",hash_content=True)
   self.assertIn("z.txt",[c[0] for c in r2.changed]); self.assertEqual(r2.same,["y.txt"])
   self.assertTrue(compare_archives(d/"a.zip",d/"a.zip").identical)
   self.assertEqual(VERSION,"5.5.0")
if __name__=="__main__": unittest.main()
