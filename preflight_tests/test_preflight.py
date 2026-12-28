import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import preflight

ROOT = Path(preflight.__file__).parent

class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.manifest = self.base / 'checks.json'
        self.job = {'id': 'site', 'tool': 'releasecheck', 'args': [str(ROOT / 'luxafi-releasecheck/examples/demo'), '--strict']}

    def tearDown(self):
        self.temp.cleanup()

    def write(self, jobs=None):
        self.manifest.write_text(json.dumps({'version': 1, 'checks': jobs if jobs is not None else [self.job]}), encoding='utf-8')
        return self.manifest

    def cli(self, *args, cwd=None):
        return subprocess.run([sys.executable, '-B', str(ROOT / 'preflight.py'), *map(str, args)], cwd=cwd, capture_output=True, text=True, timeout=30)

    def invalid(self, data):
        self.manifest.write_bytes(data)
        with self.assertRaises((preflight.ManifestError, RecursionError)):
            preflight.load_manifest(self.manifest)

    def test_list_has_all_six(self):
        p = self.cli('list')
        self.assertEqual(p.returncode, 0)
        self.assertEqual({line.split()[0] for line in p.stdout.splitlines()}, set(preflight.TOOLS))

    def test_direct_run_and_exit(self):
        p = self.cli('run', 'releasecheck', *self.job['args'], '--json')
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)['errors'], 0)
        p = self.cli('run', 'subtitlecheck', ROOT / 'luxafi-subtitlecheck/examples/broken.srt')
        self.assertEqual(p.returncode, 1)

    def test_direct_help(self):
        self.assertEqual(self.cli('run', 'csvcontract', '--help').returncode, 0)

    def test_unknown_tool_rejected(self):
        self.assertEqual(self.cli('run', 'not-a-tool').returncode, 2)

    def test_batch_real_six(self):
        p = self.cli('batch', ROOT / 'examples/preflight-batch.json', '--json', cwd=self.base)
        self.assertEqual(p.returncode, 0, p.stderr)
        doc = json.loads(p.stdout)
        self.assertEqual(doc['summary'], {'pass': 6, 'findings': 0, 'error': 0})
        self.assertTrue(all(isinstance(x['report'], dict) for x in doc['checks']))

    def test_batch_real_findings(self):
        bad = {'id': 'bad', 'tool': 'subtitlecheck', 'args': [str(ROOT / 'luxafi-subtitlecheck/examples/broken.srt')]}
        p = self.cli('batch', self.write([self.job, bad]), '--json')
        self.assertEqual(p.returncode, 1)
        doc = json.loads(p.stdout)
        self.assertEqual([x['id'] for x in doc['checks']], ['site', 'bad'])
        self.assertEqual(doc['summary']['findings'], 1)

    def test_input_error_precedes_findings_and_does_not_stop(self):
        jobs = [{'id': 'missing', 'tool': 'csvcontract', 'args': ['__missing.csv', '__missing.json']}, self.job, {'id': 'bad', 'tool': 'subtitlecheck', 'args': [str(ROOT / 'luxafi-subtitlecheck/examples/broken.srt')]}]
        p = self.cli('batch', self.write(jobs), '--json')
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)['summary'], {'pass': 1, 'findings': 1, 'error': 1})
        self.assertNotIn('report', json.loads(p.stdout)['checks'][0])

    def test_relative_paths_from_manifest(self):
        (self.base / 'example').mkdir()
        (self.base / 'example/index.html').write_text('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Example</title></head><body><h1>Example</h1></body></html>', encoding='utf-8')
        self.job['args'] = ['example']
        p = self.cli('batch', self.write(), '--json', cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_read_only_input_and_manifest(self):
        path = self.base / 'captions.srt'
        path.write_text('1\n00:00:00,000 --> 00:00:02,000\nTest\n', encoding='utf-8')
        self.write([{'id': 'captions', 'tool': 'subtitlecheck', 'args': ['captions.srt']}])
        before = (path.read_bytes(), self.manifest.read_bytes())
        self.assertEqual(self.cli('batch', self.manifest).returncode, 0)
        self.assertEqual(before, (path.read_bytes(), self.manifest.read_bytes()))
        self.assertEqual({p.name for p in self.base.iterdir()}, {'checks.json', 'captions.srt'})

    def test_duplicate_keys(self):
        self.invalid(b'{"version":1,"version":1,"checks":[]}')

    def test_non_utf8(self):
        self.invalid(b'\xff')

    def test_bad_version(self):
        self.invalid(b'{"version":true,"checks":[]}')

    def test_empty_batch(self):
        self.invalid(b'{"version":1,"checks":[]}')

    def test_large_manifest(self):
        self.invalid(b' ' * (preflight.MAX_MANIFEST + 1))

    def test_duplicate_ids(self):
        self.write([self.job, self.job])
        with self.assertRaises(preflight.ManifestError): preflight.load_manifest(self.manifest)

    def test_unknown_fields_and_tools(self):
        for job in [{**self.job, 'tool': 'sh'}, {**self.job, 'command': 'not accepted'}, {**self.job, 'tool': []}]:
            with self.subTest(job=job):
                self.write([job])
                with self.assertRaises(preflight.ManifestError): preflight.load_manifest(self.manifest)

    def test_invalid_arguments(self):
        for args in [[], [None], [''], ['\x00'], ['--help'], ['--json'], ['x' * 4097], ['x'] * 101]:
            with self.subTest(args_len=len(args)):
                self.write([{**self.job, 'args': args}])
                with self.assertRaises(preflight.ManifestError): preflight.load_manifest(self.manifest)

    def test_unpaired_unicode_surrogates_fail_before_any_job(self):
        for argument in ['\ud800', '\udc80', 'name\udfff.csv']:
            with self.subTest(argument=ascii(argument)):
                self.write([self.job, {**self.job, 'id': 'bad', 'args': [argument]}])
                with patch('preflight.batch_job') as runner, contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(preflight.run_batch(self.manifest, True), 2)
                    runner.assert_not_called()
                p = self.cli('batch', self.manifest, '--json')
                self.assertEqual(p.returncode, 2)
                self.assertIn('unpaired Unicode surrogates', p.stderr)
                self.assertNotIn('Traceback', p.stderr)

    def test_unicode_scalar_arguments_remain_valid(self):
        for argument in ['मीडिया.csv', 'caf\u00e9.csv', '\U0001f600.csv']:
            with self.subTest(argument=argument):
                self.write([{**self.job, 'args': [argument]}])
                self.assertEqual(preflight.load_manifest(self.manifest)[0]['args'], [argument])

    def test_input_validation_runs_before_any_job(self):
        self.write([self.job, {**self.job, 'tool': 'sh'}])
        with patch('preflight.batch_job') as runner, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(preflight.run_batch(self.manifest, True), 2)
            runner.assert_not_called()

    def test_shell_metacharacters_are_literal_arguments(self):
        self.job['args'] = ["file; echo unsafe"]
        with patch('preflight.subprocess.run', return_value=subprocess.CompletedProcess([], 0, b'{}', b'')) as runner:
            row = preflight.batch_job(self.job, self.base)
        self.assertEqual(row['status'], 'pass')
        args, kwargs = runner.call_args
        self.assertIn('file; echo unsafe', args[0])
        self.assertNotIn('shell', kwargs)
        self.assertEqual(kwargs['cwd'], self.base)

    def test_invalid_report_never_passes(self):
        for output in [b'not JSON', b'[]', b'\xff']:
            with patch('preflight.subprocess.run', return_value=subprocess.CompletedProcess([], 0, output, b'')):
                self.assertEqual(preflight.batch_job(self.job, self.base)['reason'], 'invalid_tool_report')

    def test_timeout(self):
        with patch('preflight.subprocess.run', side_effect=subprocess.TimeoutExpired([], 120)):
            self.assertEqual(preflight.batch_job(self.job, self.base)['reason'], 'timeout')

    def test_unable_to_start(self):
        with patch('preflight.subprocess.run', side_effect=OSError):
            self.assertEqual(preflight.batch_job(self.job, self.base)['reason'], 'unable_to_start')

    def test_large_report(self):
        with patch('preflight.MAX_REPORT_BYTES', 2), patch('preflight.subprocess.run', return_value=subprocess.CompletedProcess([], 0, b'{"x":1}', b'')):
            self.assertEqual(preflight.batch_job(self.job, self.base)['reason'], 'report_too_large')

    def test_stderr_not_in_summary(self):
        with patch('preflight.subprocess.run', return_value=subprocess.CompletedProcess([], 2, b'', b'private example message')):
            row = preflight.batch_job(self.job, self.base)
        self.assertNotIn('private example message', json.dumps(row))

if __name__ == '__main__':
    unittest.main()
