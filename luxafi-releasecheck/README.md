# ReleaseCheck

A small, dependency-free Python CLI for checking static websites before you distribute a ZIP or deploy a folder. Intended for independent web developers, theme authors, and maintainers of documentation websites.

## Quick start

Requires Python 3.10 or newer. No installs, cloud accounts, or API keys.

```sh
python releasecheck.py ./site
python releasecheck.py ./site.zip --json
python releasecheck.py ./site --strict
python releasecheck.py ./site --mount-prefix /project/
python -m unittest discover -s tests -v
```

Exit status: 0 (pass), 1 (errors or strict-mode warnings), 2 (unreadable input).
The checker does not modify, extract, execute, or upload your files. It checks local HTML/CSS references and responsive image candidates, path escapes, case mismatches, URL anchors, common accessibility metadata, duplicate paths, potentially sensitive filenames, and basic packaging signals. Warnings are prompts for human review.

## Known limitations

A release preflight is not a browser test or a security scanner. JavaScript-generated links, complex CSS imports and full CSS syntax, non-UTF-8 files, JS modules, remote URLs and dynamically generated routes are not comprehensively checked. Use --mount-prefix when deploying to a subdirectory such as GitHub Pages project sites. Simple local HTML base URLs and inline CSS references are checked; external base references are skipped and all base elements are flagged for browser testing. No live URLs are requested. Directory symlinks are skipped and source scanning is limited to 8 MiB per file, 128 MiB of total source and 20,000 entries, and 10,000 reported findings. Archive resource contents are not CRC-checked and ZIP central directory metadata is read before entry limits are enforced.

## Maintainer plan

Run tests on real releases; open issues for reproducible false positives; add test fixtures with each correction; publish versioned releases. Contributions should include a minimal fixture and expected report. Do not post real credentials in issues.

Licensed under MIT; see the repository LICENSE.

Responsive-image checks are informed by [a real srcset parsing report](https://github.com/lycheeverse/lychee/issues/2347). ReleaseCheck is independent of Lychee; it does not fix or modify that project.

Version 0.4.0 additionally detects unsafe archive directory entries, file/directory collisions and case/Unicode-normalized directory collisions. These are portability checks, not security certification.
