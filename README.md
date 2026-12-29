# Luxafi Preflight

Six small, offline checks for common website, 3D, media and data handoff problems. Run them before sending work to a client, deploying a static site or importing data. Each utility is independent and read-only: no account, API key, or paid service is required.

| Tool | What it checks | Version | Regression tests |
|---|---|---|---:|
| [ReleaseCheck](luxafi-releasecheck/) | Website ZIP/folder paths, HTML/CSS links and release portability | 0.4.0 | 29 |
| [PanoCheck](luxafi-panocheck/) | Pannellum scene graphs, images, tiles and configuration | 0.4.1 | 53 |
| [AssetRisk](luxafi-gltfcheck/) | glTF/GLB package dependencies and portable asset paths | 0.1.0 | 41 |
| [SubtitleCheck](luxafi-subtitlecheck/) | SRT/WebVTT cue timing, structure and translation coverage | 0.1.0 | 52 |
| [MediaHandoffCheck](luxafi-mediahandoff/) | Image delivery manifest, dimensions, corruption and completeness | 0.1.0 | 37 |
| [CSVContract](luxafi-csvcontract/) | CSV quoting, schema, row widths and required values | 0.1.0 | 60 |

**Early release:** these are narrow preflight checks, not comprehensive format validators, security scanners, browser tests or production certification. The individual READMEs include examples, authoritative documentation, real developer issue references and known limitations. No upstream endorsement or existing adoption is claimed.

## Quick start

Python 3.10+ is the intended runtime. The four pure-Python tools require no extra dependencies. PanoCheck can run in paths-only mode without Pillow; its image checks and MediaHandoffCheck require Pillow. To run every test in an isolated environment:

```sh
python -m venv .venv
# Activate .venv using your platform's usual command
python -m pip install -r luxafi-mediahandoff/requirements.txt
python luxafi-oss-portfolio/verify_all.py
```

Cross-platform QC (2026-12-26): Linux / Python 3.12.16 / Pillow 13.0.0: all 295 regression tests passed. macOS 15.3.2 (Apple Silicon) / Python 3.15.2 / Pillow 13.0.0: 293 passed, 2 skipped for case-insensitive and Unicode-normalizing filesystem behavior, no failures. All 20 controlled CLI checks passed on both. No Windows results were available for that earlier main-branch revision. All example assets are synthetic. Each utility's README contains a CLI command for a valid example and the applicable output format.

Cross-platform CI (2026-12-27, draft [PR #3](https://github.com/nidhindavis03-ctrl/luxafi-preflight/pull/3), tested commit [`484d2c8`](https://github.com/nidhindavis03-ctrl/luxafi-preflight/commit/484d2c8d5ba50e96b9678b81a21e7d8df933b5cf), Python 3.12 and Pillow 13.0.0):

| Standard hosted runner | Regression suites | Controlled CLI checks |
|---|---|---|
| [Windows 2025](https://github.com/nidhindavis03-ctrl/luxafi-preflight/actions/runs/52060248133/job/161503064060) | 295 passed, 1 intentional case-insensitive filesystem skip, 0 failed | 20/20 |
| [Ubuntu 24.04](https://github.com/nidhindavis03-ctrl/luxafi-preflight/actions/runs/52060248133/job/161503064923) | 296 passed, 0 skipped, 0 failed | 20/20 |
| [macOS 15](https://github.com/nidhindavis03-ctrl/luxafi-preflight/actions/runs/52060248133/job/161503062630) | Cancelled before test steps; not verified | Not run |

The Windows and Ubuntu jobs both verified the additional PanoCheck directory-link regression. The overall [workflow run](https://github.com/nidhindavis03-ctrl/luxafi-preflight/actions/runs/52060248133) was marked unsuccessful because macOS was cancelled. These are results for this draft branch's exact code revision, not a claim that the branch is merged, the matrix is fully green, or the newer Unicode-validation draft has passed Windows. The earlier macOS baseline above is a separate version and test environment.

## Unified runner (0.1.0)

Use one command for all six checkers instead of moving between directories. A reusable JSON manifest lets a team repeat the same set of checks before each delivery.

```sh
python preflight.py list
python preflight.py run releasecheck path/to/site --strict
python preflight.py batch examples/preflight-batch.json
python preflight.py batch examples/preflight-batch.json --json > report.json
python -B -m unittest discover -s preflight_tests -v
```

The included batch contains six synthetic passing examples. Each job selects a fixed checker and passes its documented arguments; no arbitrary shell commands are accepted. A batch's relative input paths resolve from the manifest's directory. The direct `run` command uses your current working directory and passes through the checker's arguments and exit status.

See [batch manifest format and limits](docs/batch-runner.md). Batch reports contain the original checker JSON findings, not just a single overall pass. Review them locally before sharing because they can contain filenames, paths or other input-derived information. The unified runner makes no network requests and has no new dependencies; Pillow is still required for the two image checks. The local regression suite includes 24 runner tests and 272 checker tests. See the cross-platform QC results above.

## Maintenance and contributions

Report an observed problem with a minimal synthetic fixture and a description of expected versus actual behavior. See [CONTRIBUTING.md](CONTRIBUTING.md). Please avoid customer assets, private data, and credentials. These tools are intended to be improved through reproducible real-world feedback, targeted regression tests and versioned releases.

## Roadmap (planned)

The long-term goal is a unified, approachable quality-control toolkit for developers and creative professionals. The initial utilities were built with AI-assisted development, human direction, and reproducible testing. Upcoming priorities are:

- A graphical interface that runs the six checks locally and makes findings easier to understand.
- More reusable report formats and automated workflows, building on the released unified batch runner.
- Complete the hosted cross-platform matrix (Windows and Ubuntu verified on the draft; macOS 15 remains inconclusive) and extend checks to more supported Python versions.
- Improvements driven by genuine user reports, minimal reproductions, regression tests, and transparent versioned releases.

This is an early project. These items are plans, not released features or claims of public adoption.

## License

[MIT](LICENSE), copyright 2026 Luxafi Digital.
