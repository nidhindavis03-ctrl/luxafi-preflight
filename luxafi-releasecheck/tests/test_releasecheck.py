import tempfile, unittest, zipfile, subprocess, sys, json
from pathlib import Path
from releasecheck import inspect
PAGE='<html lang="en"><head><title>Test</title><meta name="viewport" content="width=device-width"></head><body>{}</body></html>'
class Tests(unittest.TestCase):
    def test_good(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('<img src="logo.svg" alt=""><a href="#x">Go</a><p id="x">x</p>'))
            (p/'README.md').write_text('test');(p/'logo.svg').write_text('<svg/>')
            a=inspect(p);self.assertEqual((a['errors'],a['warnings']),(0,0))
    def test_missing_refs_case_escape_anchor(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('<a href="../x">a</a><img src="Logo.svg"><a href="#missing">b</a><script src="404.js"></script>'))
            (p/'logo.svg').write_text('<svg/>')
            codes={x['code'] for x in inspect(p)['findings']}
            self.assertTrue({'outside-root','case-mismatch','missing-alt','missing-anchor','broken-reference'}<=codes)
    def test_unsafe_zip_and_sensitive(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'site.zip'
            with zipfile.ZipFile(p,'w') as z:
                z.writestr('index.html',PAGE.format('ok'));z.writestr('../bad','bad');z.writestr('.env','not a real secret')
            codes={x['code'] for x in inspect(p)['findings']}
            self.assertTrue({'unsafe-path','sensitive-name'}<=codes)
    def test_css_and_nested_links(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('<a href="docs/">Docs</a><link rel="stylesheet" href="style.css">'))
            (p/'docs').mkdir();(p/'docs/index.html').write_text(PAGE.format('<a href="../index.html">Home</a>'))
            (p/'style.css').write_text('body{ background:url(image.png) } /* url(ignored.png) */')
            codes=[x['code'] for x in inspect(p)['findings']]
            self.assertEqual(codes.count('broken-reference'),1)
    def test_deployment_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'index.html').write_text(PAGE.format('<img src="/project/logo.svg" alt=""><img src="/logo.svg" alt="">'))
            (p/'logo.svg').write_text('<svg/>')
            result=inspect(p,"/project/")
            self.assertEqual([x["code"] for x in result["findings"]].count("outside-mount"),1)
            self.assertNotIn("broken-reference",[x["code"] for x in result["findings"]])
    def test_base_href_warns(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('<base href="/assets/"><img src="pic.jpg" alt="">'))
            result=inspect(p)
            self.assertIn("base-href",[x["code"] for x in result["findings"]])
            self.assertIn("broken-reference",[x["code"] for x in result["findings"]])
    def test_css_import(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('<link href="style.css" rel="stylesheet">'))
            (p/'style.css').write_text('@import "missing.css";')
            self.assertIn("broken-reference",[x["code"] for x in inspect(p)["findings"]])
    def test_mount_reject_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):inspect(Path(d),"https://example.com/")
    def test_responsive_image_candidates(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'small.png').write_text('')
            variants=['small.png, large.png 2x','small.png 1x , large.png 2x','small.png 1x,, large.png 2x',', small.png 1x, large.png 2x','data:image/png;base64,abc 1x, large.png 2x']
            for srcset in variants:
                with self.subTest(srcset=srcset):
                    (p/'index.html').write_text(PAGE.format(f'<img srcset="{srcset}" alt="">'))
                    broken=[f for f in inspect(p)['findings'] if f['code']=="broken-reference"]
                    self.assertEqual(len(broken),1);self.assertIn('large.png',broken[0]['message'])
    def test_picture_source_and_preload(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('<picture><source srcset="desktop.webp 2x"><img src="phone.webp" alt=""></picture><link rel="preload" as="image" imagesrcset="hero.webp 1x">'))
            broken=[f for f in inspect(p)['findings'] if f['code']=="broken-reference"]
            self.assertEqual(len(broken),3)
    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('<a href="notfound">go</a>'))
            result=subprocess.run([sys.executable,'releasecheck.py',d,'--json'],capture_output=True,text=True)
            self.assertEqual(result.returncode,1);self.assertEqual(json.loads(result.stdout)['errors'],1)
if __name__=='__main__':unittest.main()
