#!/usr/bin/env python3
"""Run Luxafi Preflight checks from one command or a trusted batch manifest."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
TOOLS = {
    'releasecheck': ('luxafi-releasecheck/releasecheck.py', 'Static website release'),
    'panocheck': ('luxafi-panocheck/panocheck.py', 'Panorama tour package'),
    'gltfcheck': ('luxafi-gltfcheck/gltfcheck.py', '3D model asset delivery'),
    'subtitlecheck': ('luxafi-subtitlecheck/subtitlecheck.py', 'Subtitle delivery'),
    'mediahandoff': ('luxafi-mediahandoff/mediahandoff.py', 'Still-image delivery'),
    'csvcontract': ('luxafi-csvcontract/csvcontract.py', 'CSV data contract'),
}
MAX_MANIFEST = 256 * 1024
MAX_CHECKS = 40
MAX_REPORT_BYTES = 16 * 1024 * 1024
TIMEOUT = 120

class ManifestError(ValueError):
    pass

def unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ManifestError('duplicate JSON object key')
        result[k] = v
    return result

def load_manifest(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            raise ManifestError('manifest exceeds 256 KiB')
        doc = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_pairs)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError('manifest is unreadable or invalid UTF-8 JSON') from exc
    if not isinstance(doc, dict) or set(doc) != {'version', 'checks'} or type(doc['version']) is not int or doc['version'] != 1:
        raise ManifestError('expected exactly version 1 and checks')
    checks = doc['checks']
    if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
        raise ManifestError('checks must contain 1 to 40 jobs')
    ids = set()
    for i, job in enumerate(checks, 1):
        def fail(reason):
            raise ManifestError(f'job {i}: {reason}')
        if not isinstance(job, dict) or set(job) != {'id', 'tool', 'args'}:
            fail('expected exactly id, tool and args')
        ident, tool, args = job['id'], job['tool'], job['args']
        if not isinstance(ident, str) or not ident or len(ident) > 80 or not all(c.isascii() and (c.isalnum() or c in '-_.') for c in ident):
            fail('id must be 1–80 ASCII letters, digits, hyphens, dots or underscores')
        if ident in ids:
            fail('duplicate id')
        ids.add(ident)
        if not isinstance(tool, str) or tool not in TOOLS:
            fail('unknown tool')
        if not isinstance(args, list) or not 1 <= len(args) <= 100 or not all(isinstance(a, str) and 0 < len(a) <= 4096 and '\x00' not in a for a in args):
            fail('args must be 1–100 nonempty text arguments of at most 4096 characters')
        # JSON permits escaped lone surrogates, but they are not valid Unicode
        # scalar values and may fail or change meaning at the OS argv boundary.
        if any(any(0xD800 <= ord(c) <= 0xDFFF for c in a) for a in args):
            fail('args must not contain unpaired Unicode surrogates')
        if any(a in ('--json', '--help', '-h', '--version', '--') for a in args):
            fail('batch controls output; help/version/--json/-- are not allowed in batch arguments')
    return checks

def command(tool, args):
    return [sys.executable, '-B', str(ROOT / TOOLS[tool][0]), *args]

def batch_job(job, base):
    row = {'id': job['id'], 'tool': job['tool']}
    try:
        p = subprocess.run(command(job['tool'], [*job['args'], '--json']), cwd=base,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return {**row, 'status': 'error', 'exit_code': None, 'reason': 'timeout'}
    except OSError:
        return {**row, 'status': 'error', 'exit_code': None, 'reason': 'unable_to_start'}
    code = p.returncode
    if code not in (0, 1):
        return {**row, 'status': 'error', 'exit_code': code, 'reason': 'tool_or_input_error'}
    if len(p.stdout) > MAX_REPORT_BYTES:
        return {**row, 'status': 'error', 'exit_code': code, 'reason': 'report_too_large'}
    try:
        output = json.loads(p.stdout.decode('utf-8'))
        if not isinstance(output, dict):
            raise ValueError('expected JSON object')
    except (UnicodeError, ValueError):
        return {**row, 'status': 'error', 'exit_code': code, 'reason': 'invalid_tool_report'}
    return {**row, 'status': 'pass' if code == 0 else 'findings', 'exit_code': code, 'report': output}

def run_batch(path, as_json):
    try:
        jobs = load_manifest(path)
    except (ManifestError, RecursionError) as exc:
        print(f'Invalid batch manifest: {exc}', file=sys.stderr)
        return 2
    results = [batch_job(job, path.resolve().parent) for job in jobs]
    counts = {key: sum(r['status'] == key for r in results) for key in ('pass', 'findings', 'error')}
    if as_json:
        print(json.dumps({'version': 1, 'summary': counts, 'checks': results}, ensure_ascii=True, indent=2))
    else:
        for row in results:
            print(f"{row['id']}: {row['tool']} — {row['status']}" + (f" ({row['reason']})" if 'reason' in row else ''))
        print(f"{counts['pass']} passed; {counts['findings']} with findings; {counts['error']} unable to complete")
        print('Use --json for individual checker reports.')
    return 2 if counts['error'] else (1 if counts['findings'] else 0)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    sub.add_parser('list', help='list the six offline checkers')
    single = sub.add_parser('run', help='run an individual checker', add_help=False)
    single.add_argument('tool', choices=TOOLS)
    single.add_argument('args', nargs=argparse.REMAINDER)
    batch = sub.add_parser('batch', help='run a trusted JSON manifest')
    batch.add_argument('manifest', type=Path)
    batch.add_argument('--json', action='store_true', help='include each checker JSON report')
    options = parser.parse_args(argv)
    if options.mode == 'list':
        for name, (_, title) in TOOLS.items():
            print(f'{name:14} {title}')
        return 0
    if options.mode == 'run':
        try:
            return subprocess.run(command(options.tool, options.args)).returncode
        except OSError:
            print('Unable to start checker', file=sys.stderr)
            return 2
    return run_batch(options.manifest, options.json)

if __name__ == '__main__':
    raise SystemExit(main())
