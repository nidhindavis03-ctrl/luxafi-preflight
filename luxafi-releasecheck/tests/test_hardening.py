import io, json, stat, subprocess, sys, tempfile, unittest, warnings, zipfile
from pathlib import Path
from unittest.mock import patch
import releasecheck as rc
PAGE='<html lang="en"><head><title>Test</title><meta name="viewport" content="width=device-width">{}</head><body>{}</body></html>'
class HardeningTests(unittest.TestCase):
    def scan(self, entries=(), head='', body='', prefix='/'):
        memory=io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(memory,'w') as z:
                for key,value in [('index.html',PAGE.format(head,body)),('README',''),*entries]:z.writestr(key,value)
        memory.seek(0)
        original=zipfile.ZipFile(memory)
        with patch('releasecheck.zipfile.ZipFile',return_value=original):
            return rc.inspect(Path('mock.zip'),prefix)
    def codes(self,r):return [f['code'] for f in r['findings']]
    def test_external_base_root_not_false_positive(self):
        self.assertEqual(self.codes(self.scan(head='<base href="https://cdn.example/">',body='<img src="/pic.png" alt="">')),['base-href'])
    def test_local_base_missing(self):
        self.assertEqual(self.codes(self.scan(head='<base href="/assets/">',body='<img src="bad.png" alt="">')),['broken-reference','base-href'])
    def test_local_base_valid(self):
        self.assertEqual(self.codes(self.scan([('assets/pic.png','')],'<base href="/assets/">','<img src="pic.png" alt="">')),['base-href'])
    def test_base_mount(self):
        report=self.scan([('assets/pic.png','')],'<base href="/repo/assets/">','<img src="pic.png" alt="">','/repo/')
        self.assertEqual(self.codes(report),['base-href'])
        self.assertIn('outside-mount',self.codes(self.scan(head='<base href="/other/">',body='<img src="pic.png" alt="">',prefix='/repo/')))
    def test_inline_css_resources(self):
        r=self.scan(head='<style>div {background:url(missing.png)} /* url(ignore.png) */</style>',body='<div style="background:url(other.png)"></div>')
        self.assertEqual(self.codes(r).count('broken-reference'),2)
    def test_zip_alias_paths_and_unsafe_dirs(self):
        r=self.scan([('a/./b',''),('a/b',''),('A/c',''),('a/d',''),('../outside/',''),('a//e','')])
        self.assertEqual(self.codes(r).count('unsafe-path'),3)
        self.assertIn('case-collision',self.codes(r))
    def test_file_directory_collision(self):
        self.assertIn('file-directory-collision',self.codes(self.scan([('x',''),('x/y','')])))
    def test_unicode_parent_collision(self):
        self.assertIn('case-collision',self.codes(self.scan([('caf\u00e9/a',''),('cafe\u0301/b','')])))
    def test_duplicate_file(self):
        self.assertIn('duplicate-path',self.codes(self.scan([('x',''),('x','')])))
    def test_case_sensitive_name_hint(self):
        self.assertIn('sensitive-name',self.codes(self.scan([('.ENV','')])))
    def test_zip_symlink(self):
        link=zipfile.ZipInfo('alias.html');link.create_system=3;link.external_attr=(stat.S_IFLNK|0o777)<<16
        self.assertIn('symlink',self.codes(self.scan([(link,'../outside')])))
    def test_invalid_utf8(self):
        self.assertIn('unreadable-source',self.codes(self.scan([('bad.css',b'\xff\xfe')])))
    def test_source_size_limit(self):
        with patch.object(rc,'MAX_FILE',100):
            self.assertIn('scan-limit',self.codes(self.scan([('large.css','x'*200)])))
    def test_entry_limit(self):
        with patch.object(rc,'MAX_FILES',2),self.assertRaises(ValueError):self.scan([('extra','')])
    def test_finding_cap(self):
        with patch.object(rc,'MAX_FINDINGS',1),self.assertRaises(ValueError):self.scan(body='<img src="x" alt=""><img src="y" alt="">')
    def test_cli_invalid_archive(self):
        with tempfile.TemporaryDirectory() as d:
            filename=Path(d)/'bad.zip';filename.write_bytes(b'not-a-zip')
            r=subprocess.run([sys.executable,'releasecheck.py',str(filename),'--json'],capture_output=True,text=True)
            self.assertEqual(r.returncode,2);self.assertIn('Cannot inspect release',r.stderr);self.assertNotIn('Traceback',r.stderr)
    def test_cli_strict_warning(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'index.html').write_text(PAGE.format('','ok'))
            a=subprocess.run([sys.executable,'releasecheck.py',str(p),'--json'],capture_output=True,text=True)
            b=subprocess.run([sys.executable,'releasecheck.py',str(p),'--json','--strict'],capture_output=True,text=True)
            self.assertEqual((a.returncode,b.returncode),(0,1));self.assertEqual(json.loads(b.stdout)['warnings'],1)
    def test_unsupported_compression(self):
        mem=io.BytesIO()
        with zipfile.ZipFile(mem,'w') as z:z.writestr('index.html', PAGE.format('','ok'))
        raw=bytearray(mem.getvalue())
        raw[8:10]=(99).to_bytes(2,'little')
        c=raw.find(b'PK\x01\x02')
        raw[c+10:c+12]=(99).to_bytes(2,'little')
        with patch('releasecheck.zipfile.ZipFile',return_value=zipfile.ZipFile(io.BytesIO(raw))):
            self.assertIn('unreadable-source',self.codes(rc.inspect(Path('mock.zip'))))
