# Luxafi Preflight

Six small, offline checks for common website, 3D, media and data handoff problems. Run them before sending work to a client, deploying a static site or importing data. Each utility is independent and read-only: no account, API key, or paid service is required.

| Tool | What it checks | Version | Regression tests |
|---|---|---|---:|
| [ReleaseCheck](luxafi-releasecheck/) | Website ZIP/folder paths, HTML/CSS links and release portability | 0.4.0 | 29 |
| [PanoCheck](luxafi-panocheck/) | Pannellum scene graphs, images, tiles and configuration | 0.4.0 | 49 |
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

Tested from a clean source archive on Linux with Python 3.12.16 and Pillow 13.0.0: 268 individual regression tests, and 18 controlled command invocations matched expected exit status. macOS, Windows and other Python versions have not been verified. All example assets are synthetic. Each utility's README contains a CLI command for a valid example and the applicable output format.

## Maintenance and contributions

Report an observed problem with a minimal synthetic fixture and a description of expected versus actual behavior. See [CONTRIBUTING.md](CONTRIBUTING.md). Please avoid customer assets, private data, and credentials. These tools are intended to be improved through reproducible real-world feedback, targeted regression tests and versioned releases.

## Roadmap (planned)

The long-term goal is a unified, approachable quality-control toolkit for developers and creative professionals. The initial utilities were built with AI-assisted development, human direction, and reproducible testing. Upcoming priorities are:

- A graphical interface that runs the six checks locally and makes findings easier to understand.
- Reproducible automated workflows and exportable quality reports for release and asset handoffs.
- Cross-platform tests on macOS and Windows, in addition to the verified Linux baseline.
- Improvements driven by genuine user reports, minimal reproductions, regression tests, and transparent versioned releases.

This is an early project. These items are plans, not released features or claims of public adoption.

## License

[MIT](LICENSE), copyright 2026 Luxafi Digital.
