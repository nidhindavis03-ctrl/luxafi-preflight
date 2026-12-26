#!/usr/bin/env python3
"""Run each package's documented regression suite and CLI fixtures."""
from pathlib import Path
import subprocess, sys

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = {
    ".": [
        (["-B", "-m", "unittest", "discover", "-s", "preflight_tests", "-v"], 0),
        (["-B", "preflight.py", "batch", "examples/preflight-batch.json", "--json"], 0),
    ],
    "luxafi-releasecheck": [
        (["-m","unittest","discover","-s","tests","-v"], 0),
        (["releasecheck.py","examples/demo","--strict"], 0),
    ],
    "luxafi-panocheck": [
        (["-m","unittest","discover","-s","tests","-v"], 0),
        (["panocheck.py","examples/valid/tour.json","--strict"], 0),
        (["panocheck.py","examples/broken/tour.json","--json"], 1),
    ],
    "luxafi-gltfcheck": [
        (["-m","unittest","-v"], 0),
        (["gltfcheck.py","examples/valid","--strict"], 0),
        (["gltfcheck.py","examples/broken"], 1),
    ],
    "luxafi-subtitlecheck": [
        (["-m","unittest","discover","-s","tests","-v"], 0),
        (["subtitlecheck.py","examples/reference.srt","--strict"], 0),
        (["subtitlecheck.py","examples/broken.srt"], 1),
        (["subtitlecheck.py","--reference","examples/reference.srt","examples/resegmented.vtt","--strict"],0),
        (["subtitlecheck.py","--reference","examples/reference.srt","examples/missing-translation.srt","--strict"],1),
    ],
    "luxafi-csvcontract": [
        (["-m","unittest","discover","-s","tests","-v"],0),
        (["csvcontract.py","examples/valid.csv","examples/contract.json","--strict"],0),
        (["csvcontract.py","examples/broken.csv","examples/contract.json","--json"],1),
    ],
    "luxafi-mediahandoff": [
        (["-m","unittest","discover","-s","tests","-v"],0),
        (["mediahandoff.py","examples/delivery","examples/manifest.csv","--strict"],0),
    ],
}

def main():
    failures=0; checks=0
    for name, cases in PROJECTS.items():
        for args, expected in cases:
            print(f"\n{name}: {' '.join(args)}", flush=True)
            checks += 1
            try:
                p=subprocess.run([sys.executable,*args],cwd=ROOT/name,timeout=120)
                if p.returncode != expected:
                    failures+=1;print(f"Expected {expected}, got {p.returncode}", flush=True)
            except (OSError,subprocess.TimeoutExpired) as e:
                failures+=1;print(f"Unable to run: {e}",flush=True)
    print(f"\n{checks-failures}/{checks} controlled CLI commands matched expected status.")
    return int(failures != 0)
if __name__ == "__main__":
    raise SystemExit(main())
