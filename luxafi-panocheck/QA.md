# PanoCheck v0.4.0 review verification

Date: 2026-12-25. Python 3.12.16 / Pillow 13.0.0 on Linux cloud environment.

- Original suite: 23 tests passed before changes.
- Revised suite: 49 tests passed, including 26 new regression tests (one uses 300 seeded malformed configurations and verifies repeatable results). No skipped tests in this environment.
- Valid sample, strict mode: exit 0, 0 errors, 0 warnings, 2 scenes, 2 links, 2 local assets.
- Intentionally broken sample, strict mode: exit 1, 2 errors (missing image and broken hotspot), 1 warning (unreachable scene).
- Malformed CLI input: exit 2 without a Python traceback.
- JPEG fixture: Pillow header verification succeeds after truncating JPEG data, but the new bounded pixel-decode check correctly reports invalid-image.
- Path checks exercise encoded parent traversal, external URLs without fetching, symlink escapes and loops, malformed URLs and control characters.
- Numeric, image and tile checks exercise out-of-range fields of view, invalid coordinate types, corrupted image data, odd-size edge tiles, and per-image/aggregate/reference budget warnings.

Limitations: These checks use synthetic fixtures and the shipped example tour packages, not actual customer panoramas or live browser/mobile rendering. Python 3.10/3.11 and Windows/macOS were not separately exercised. No formal security certification or browser compatibility is claimed.

Clean distribution: an independent temporary ZIP (source, README, QA record, example assets, tests; no bytecode/cache) passed ZIP integrity validation. Extracted copy re-ran all 49 tests and both CLI examples successfully.

## PanoCheck v0.4.1 cross-platform verification

Date: 2026-12-26. A clean checkout of the public main branch on macOS 15.3.2 / Apple Silicon / Python 3.15.2 initially exposed two failures: non-strict pathlib resolution followed by is_file() labeled a symlink loop as a missing asset; the strict sample test expected success even when optional Pillow was not installed. The fix uses stat() to retain resolution errors, retains missing-file behavior, and selects paths-only mode for the sample when Pillow is absent. An additional regression confirms missing-image-check warnings remain in full mode without Pillow. Three regression tests added.

- macOS without Pillow: 44 passed, 8 skipped image-dependent cases, zero failures; strict paths-only sample passed.
- macOS with an isolated venv and Pillow 13.0.0: all 52 PanoCheck tests passed. The full portfolio ran 295 tests: 293 passed, 2 MediaHandoffCheck filesystem-specific skips, zero failures. All 20 controlled CLI invocations matched expected status.
- Linux Python 3.12.16 with Pillow 13.0.0: all 52 PanoCheck tests and all 295 portfolio tests passed, no skips. All 20 controlled CLI invocations matched expected status.

All test assets are synthetic. No Windows, actual client data, in-browser rendering or formal security certification is claimed.
