# PanoCheck

Version 0.4.1 — early release.

A read-only, offline checker for Pannellum-based virtual tours. It checks a local exported deployment folder, not a live customer site. The current version targets static equirectangular, cube-map and complete multiresolution tours being prepared for handoff.

## Why?

A missing texture or incorrect scene ID may leave a room inaccessible or trap the viewer without a way back. Developers have reported real configuration mistakes in the [Pannellum issue tracker](https://github.com/mpetroff/pannellum/issues/1192). Existing tools such as Wikipano Studio also provide JSON validation; PanoCheck focuses on a standalone pre-deployment check of local package assets and the static hotspot graph.

## Usage

Python 3.10+ and optional Pillow (for dimensions, header verification and bounded pixel decoding; tested on Python 3.12.16 and Pillow 13.0.0):
```sh
python panocheck.py examples/valid/tour.json --strict
python panocheck.py examples/broken/tour.json --json
python panocheck.py ./site/config/tour.json --root ./site --viewer-dir . --json
python -m unittest discover -s tests -v
```

For image checks, install Pillow into your Python environment (`python -m pip install Pillow`). Use `--paths-only` if Pillow is not available or you want path-only checking. No account, network requests, API keys or source modifications. Exit codes: 0 pass, 1 errors (or warnings in strict mode), 2 invalid/unreadable input.

Checks: duplicate JSON keys, first scene, local image references and out-of-root paths, optional image header, bounded first-frame pixel decoding and aspect ratio verification, standard projections, finite coordinates and horizontal field of view, hotspot coordinates and destinations, reachable scenes and static return paths. See the [official configuration reference](https://pannellum.org/documentation/reference/).

PanoCheck checks complete tile pyramids (up to 3,000 expected files), validates tile edge dimensions, and warns when an equirectangular image exceeds a configurable width (default 8192 px). These checks address published [mobile texture limits](https://github.com/mpetroff/pannellum/issues/945) and [incorrect multires settings](https://github.com/mpetroff/pannellum/issues/1251). Device testing remains essential.

## Scope and limitations

Paths are interpreted relative to the viewer HTML directory and deployment root, with basePath treated as a directory prefix. A deployment with a nonstandard server routing scheme needs manual verification. Remote URLs are skipped; no private URLs are fetched. Partial or very large multires tile pyramids, dynamic video media, custom hotspot handlers, externally generated links, XMP crop/orientation metadata and in-browser WebGL behavior are not fully verified. Reachability is based only on declared scene hotspots; external navigation may be intentional. The checker reads at most 8 MiB of config data and checks at most 20,000 asset references. With Pillow installed, it verifies image headers and attempts first-frame pixel decoding up to 40 million pixels per image and 250 million cumulative pixels; it explicitly warns about skipped decodes. It does not validate every animation frame, embedded metadata, or prove image fidelity or security. File reads are bounded by the stated reference and pixel budgets, not a guaranteed execution time. It assumes stable input files during a scan (no protection against concurrent file replacement). Partial panoramas may legitimately be non-2:1.

Use synthetic or approved panoramas when filing issues; never share customer assets or credentials. This project is independent of Pannellum and is not endorsed by its maintainers.

Licensed under MIT; see the repository LICENSE.

The angular-coverage ratio heuristic checks explicit haov/vaov values and flags likely crop/projection discrepancies, inspired by [Pannellum issue #1255](https://github.com/mpetroff/pannellum/issues/1255). It cannot determine all correct viewer settings or correct distortions automatically.

### Review tests

Run `python -m unittest discover -s tests -v`. The v0.4.1 review includes 52 regression checks for invalid JSON/UTF-8, duplicate keys, symlink loops and traversal, malformed asset URLs, projection ranges, complete and partial tile metadata, edge tile dimensions, corrupted JPEG data that passes header verification, strict-mode exit codes, and resource-budget warnings. The 0.4.1 fix preserves errors for symlink loops on newer Python and makes the CLI example test select paths-only mode when Pillow is absent. See QA.md for the actual Linux and Apple Silicon macOS results. No live browser or mobile-device rendering is claimed.
