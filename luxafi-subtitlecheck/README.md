# SubtitleCheck

**0.1.0 • early release**

A dependency-free Python command-line preflight for SRT and WebVTT subtitle packages.
Check timing and text-presence problems before a video export; optionally compare
translated tracks against a supplied reference even when cue boundaries differ.

This tool only reads subtitles. It does not repair, upload, translate, render, or
overwrite them. JSON output is suitable for scripts and CI and omits cue text.

## Why check subtitle packages?

These are examples of real, publicly reported failure modes, not proof of demand
for this specific project or claims that SubtitleCheck fixes the upstream software:

- [webvtt-py #13](https://github.com/glut23/webvtt-py/issues/13): a maintainer identified missing separators and an empty line interrupting a cue among malformed input examples.
- [WhisperX #1315](https://github.com/m-bain/whisperX/issues/1315): a report of premature and overlapping cue timings. The checker flags structural overlap, not whether speech matches.
- [Subtitle Edit #5309](https://github.com/SubtitleEdit/subtitleedit/issues/5309) and [#2545](https://github.com/SubtitleEdit/subtitleedit/issues/2545): translation templates and original subtitle tracks can lose timing alignment without review.
- [Buzz #1339](https://github.com/chidiwilliams/buzz/issues/1339): unexpectedly long cues during silent stretches. A configurable duration warning is useful evidence, not audio synchronization proof.

Existing alternatives include [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit)
and [subtimer](https://github.com/soplinger/subtimer), which already address subtitle
editing and linting. The narrow goal here is a small, portable, read-only
delivery gate: check multiple files and compare visible time coverage with a
reference, or enforce exact cue timings for translation templates. No claim is
made that those alternatives cannot perform equivalent checks.

## Quick start

Python 3.10+; no dependencies or installation. In the extracted directory:

```sh
python subtitlecheck.py examples/reference.srt --strict
python subtitlecheck.py examples/broken.srt
python subtitlecheck.py --reference examples/reference.srt examples/resegmented.vtt --strict
python subtitlecheck.py --reference examples/reference.srt examples/missing-translation.srt --strict
python subtitlecheck.py --reference examples/reference.srt examples/resegmented.vtt --exact-template
```

The first and third commands should pass. The second reports errors. The fourth
flags a missing interval; the fifth intentionally fails because the translation
was resegmented rather than retaining the exact same cue boundaries.

Check several localized files (they may mix SRT and VTT):

```sh
python subtitlecheck.py --reference en.srt es.vtt hi.srt --media-duration 50 --strict --json
```

All duration arguments are decimal **seconds**, with millisecond precision.
If video duration is known, supply `--media-duration` (the tool does not read
media metadata). Use `--overlap error` for a delivery workflow that forbids
overlap; `--overlap ignore` when intentional overlaps are allowed.

## Checks and defaults

| Check | Default |
|---|---|
| Malformed timing lines/ranges, missing WebVTT header/separator, no parsed cues | Error |
| Recovered missing cue separators | Error |
| Cue end no later than start, unsorted start time, end after supplied media duration | Error |
| SubRip index missing or discontinuous | Warning |
| Empty visible text | Warning |
| Overlap with another cue (including nesting) | Warning |
| Duration shorter than 0.5 s or longer than 7 s | Warning |
| Estimated reading speed above 20 character units/s | Warning |
| Reference caption coverage missing or extra for at least 1 s | Warning |
| Exact template count and timing mismatch (opt-in) | Error |

`--min-duration 0`, `--max-duration 0`, or `--max-cps 0` individually
disable the corresponding style warning. `--coverage-gap 0.1` reports
differences at least 100 ms long. `--exact-template` instead compares
corresponding cue times by sequence; only apply it when exact reuse of a
reference timeline is part of the delivery requirement.

Time coverage compares the **union** of positive-duration visible-caption
intervals. It distinguishes gaps from resegmentation but cannot determine whether
the target text is meaningful, accurately translated, or actually synchronized
to the audio. Different languages, caption types, and editorial decisions may
legitimately differ. Every overlap warning references a preceding active cue;
the tool is not an exhaustive enumeration of all overlapping cue pairs.

Reading speed is a rough heuristic: non-space Unicode code points after basic
tag removal and entity decoding, excluding combining marks and format controls.
It is not a grapheme, syllable, language-specific, or broadcaster-compliance
measurement. Set project-specific thresholds or disable the heuristic.

Exit codes:
- **0:** no errors (warnings do not fail unless strict)
- **1:** errors or warnings with `--strict`
- **2:** unsupported input, read/encoding error, or invalid arguments.

JSON reports their path, format, parsed cue count, error/warning counts, and
line-numbered findings with machine-readable codes. Input errors print to
stderr and exit 2. No output file is created; redirect stdout yourself if needed.

## Format boundaries

The format basis is [W3C WebVTT](https://www.w3.org/TR/webvtt/) and the
[Library of Congress SubRip description](https://www.loc.gov/preservation/digital/formats/fdd/fdd000569.shtml).
WebVTT permits overlapping subtitle cues, unlike a chapter track; thus overlaps
are warnings by default. This is a **preflight**, not a full SRT or WebVTT
specification parser. Only UTF-8 text files (optional BOM), LF/CRLF/CR line
endings, canonical SRT comma timestamps and WebVTT dot timestamps are supported.
Legacy SRT encodings and positional timing line extensions are not supported.
WebVTT cue settings and NOTE/STYLE/REGION contents are not fully validated,
inline timing/markup is not semantically interpreted, and HLS timestamp maps
are not applied. It does not inspect actual playback, speech synchronization,
browser rendering, subtitles inside container files, SDH requirements, or
broadcast-specific rules. Missing-separator recovery is heuristic; inspect the
source if it reports a boundary incorrectly. Files larger than 16 MiB or more
than 100,000 parsed cues are outside the intended scope.

## Verify

```sh
python -B -m unittest discover -s tests -v
```

All example files are original synthetic fixtures; no downloaded captions or
third-party assets are included.

## Release status

Licensed under MIT; see the repository LICENSE.
