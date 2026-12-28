# Unified batch runner

## Purpose

The original six independent commands solve different handoff checks, but issuing each by hand makes it easy to skip checks or lose the results. The runner keeps that workflow in one repeatable local manifest. It works alongside existing project tools and does not replace their underlying checks or their format limitations.

## Manifest version 1

Create a UTF-8 JSON file next to your handoff inputs. Each entry has a unique short ID, one of the six names from `python preflight.py list`, and an array of the same arguments you would pass to that checker. Example:

```json
{
  "version": 1,
  "checks": [
    {"id": "site", "tool": "releasecheck", "args": ["site", "--strict"]},
    {"id": "captions", "tool": "subtitlecheck", "args": ["captions.srt", "--strict"]}
  ]
}
```

Relative input paths resolve from the manifest directory. Absolute input paths are allowed. The manifest must come from a trusted author; do not run a manifest containing paths or configuration you have not reviewed. This runner is not a file-access sandbox. It accepts only the six built-in checker scripts and invokes Python directly without a shell. It does not evaluate embedded commands. Batch manages the individual checkers' JSON output; do not include `--json`, `--help`, `-h`, `--version`, or `--` in batch arguments.

```sh
python preflight.py batch checks.json
python preflight.py batch checks.json --json > report.json
```

Each check runs in order even after findings or a tool failure. Exit 0 means all checks passed; 1 means at least one check returned findings; 2 means at least one check could not complete or the manifest was invalid. The JSON summary distinguishes these cases and includes each completed checker's original JSON object. Child stderr and raw argument lists are not copied into batch summaries; to diagnose a tool error, run that checker individually with `preflight.py run TOOL ...`. Warnings follow the underlying checker's strict-mode settings. JSON reports may contain user-provided names and paths or other input-derived findings, so review before publishing or sharing. No report file is written unless you redirect stdout yourself.

## Limits and boundaries

Manifest: 256 KiB, 1–40 jobs, unique ASCII IDs (1–80 letters, digits, dot, hyphen or underscore), up to 100 arguments per job and 4096 characters per argument. Arguments must contain valid Unicode scalar values; escaped unpaired surrogates are rejected before any job runs, while ordinary non-ASCII and supplementary-plane characters remain supported. Each batch child has a 120-second timeout. The runner rejects a captured child report over 16 MiB; this check occurs after capture and is not a hard memory cap. The individual checkers retain their own resource budgets and supported formats. Direct `run` does not impose a timeout. The runner uses the current Python interpreter; Pillow must be installed to run the image-dependent checks. No network, credentials or paid service is needed. A successful run does not certify overall production readiness, security or correctness.

## Verification

Run `python -B -m unittest discover -s preflight_tests -v` for runner tests. `python -B luxafi-oss-portfolio/verify_all.py` checks all six original tool suites and documented examples plus the runner tests and synthetic batch. Report bugs with synthetic fixtures, never confidential client data.
