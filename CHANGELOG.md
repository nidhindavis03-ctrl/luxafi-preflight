# Changelog

## Unified runner and macOS path fix (2026-12-26)

- Add unified runner 0.1.0 for reusable batch manifests and per-check JSON reports; 24 regression tests.
- PanoCheck 0.4.1: preserve symlink-loop resolution errors on newer Python and test the documented paths-only behavior without optional Pillow. Three added regression tests.
- Linux: all 295 tests passed; macOS Apple Silicon: 293 passed, 2 filesystem-dependent skips, no failures. All 20 controlled CLI checks passed on both; Windows is unverified.

## Initial public source release (2026-12-25)

- ReleaseCheck 0.4.0 and PanoCheck 0.4.0 include additional path and malformed-input regression checks.
- AssetRisk 0.1.0, SubtitleCheck 0.1.0, MediaHandoffCheck 0.1.0 and CSVContract 0.1.0 are early standalone tools.
- 268 regression tests passed on Linux in the reviewed source archive; no broader platform certification is claimed.
