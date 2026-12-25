from pathlib import Path
import hashlib
import json
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import subtitlecheck as sc

ROOT = Path(__file__).resolve().parents[1]
SRT = "1\n00:00:01,000 --> 00:00:03,000\nHello!\n\n2\n00:00:04,000 --> 00:00:06,000\nSee you.\n"


def codes(report):
    return [f.code for f in report.findings]


def _check(text, fmt="srt", **kwargs):
    report = sc.parse(text, fmt)
    sc.lint(report, **kwargs)
    return report


class ParserTests(unittest.TestCase):
    def test_valid_srt(self):
        r = _check(SRT)
        self.assertEqual(len(r.cues), 2)
        self.assertEqual(r.findings, [])

    def test_crlf_bom(self):
        r = _check("\ufeff" + SRT.replace("\n", "\r\n"))
        self.assertEqual(r.findings, [])

    def test_vtt_controls_and_ids(self):
        r = _check("WEBVTT test\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:0\n\nNOTE example\nhello\n\nSTYLE\n::cue { color: lime }\n\nREGION\nid:foo\n\ncaption-1\n00:01.000 --> 00:03.000 align:start\n<v Alex>hello</v>\n", "vtt")
        self.assertEqual(len(r.cues), 1)
        self.assertEqual(r.findings, [])

    def test_vtt_hourless(self):
        r = _check("WEBVTT\n\n01:00.123 --> 01:02.456\nTest\n", "vtt")
        self.assertEqual(r.cues[0].start, 60123)
        self.assertEqual(r.cues[0].end, 62456)

    def test_vtt_missing_header(self):
        self.assertIn("HEADER", codes(_check("00:01.000 --> 00:02.000\nhello\n", "vtt")))

    def test_vtt_missing_header_separator(self):
        self.assertIn("HEADER_SEPARATOR", codes(_check("WEBVTT\n00:01.000 --> 00:02.000\nhello\n", "vtt")))

    def test_bad_timestamp(self):
        self.assertIn("TIMING_RANGE", codes(_check(SRT.replace("00:00:03,000", "00:00:65,000"))))

    def test_bad_syntax(self):
        self.assertIn("TIMING_SYNTAX", codes(_check(SRT.replace("00:00:03,000", "00:00:03.000"))))

    def test_no_cues(self):
        self.assertIn("NO_CUES", codes(_check("")))

    def test_missing_separator_srt(self):
        r = _check(SRT.replace("Hello!\n\n2", "Hello!\n2"))
        self.assertEqual(len(r.cues), 2)
        self.assertIn("MISSING_SEPARATOR", codes(r))

    def test_missing_separator_vtt(self):
        r = _check("WEBVTT\n\n00:00.000 --> 00:01.000\nA\n00:01.000 --> 00:02.000\nB\n", "vtt")
        self.assertEqual(len(r.cues), 2)
        self.assertIn("MISSING_SEPARATOR", codes(r))

    def test_missing_payload(self):
        self.assertIn("EMPTY_PAYLOAD", codes(_check("WEBVTT\n\n00:01.000 --> 00:02.000\n\n", "vtt")))

    def test_late_style(self):
        self.assertIn("LATE_BLOCK", codes(_check("WEBVTT\n\n00:01.000 --> 00:02.000\nHi\n\nSTYLE\n::cue {color:lime}\n", "vtt")))

    def test_long_hours_and_boundaries(self):
        r = _check("1\n24:59:59,999 --> 25:00:00,000\nX", min_ms=0, max_cps=0)
        self.assertEqual(r.cues[0].end - r.cues[0].start, 1)
        self.assertEqual(r.findings, [])
        self.assertIn("TIMING_RANGE", codes(_check("WEBVTT\n\n60:00.000 --> 60:01.000\nA", "vtt")))

    def test_dot_comma_separation(self):
        r = _check("WEBVTT\n\n00:01,000 --> 00:02,000\nA", "vtt")
        self.assertIn("TIMING_SYNTAX", codes(r))
        self.assertIn("NO_CUES", codes(r))

    def test_millisecond_precision_and_arrow_spaces(self):
        self.assertIn("TIMING_SYNTAX", codes(_check(SRT.replace(",000", ",00"))))
        self.assertIn("TIMING_SYNTAX", codes(_check(SRT.replace(" --> ", "-->"))))

    def test_nul_rejected(self):
        self.assertIn("NUL", codes(_check(SRT + "\0")))

    def test_malformed_does_not_hide_later_cue(self):
        r = _check(SRT.replace("00:00:03,000", "bad"))
        self.assertEqual(len(r.cues), 1)
        self.assertEqual(r.cues[0].identifier, "2")

    def test_whitespace_line_is_not_vtt_separator(self):
        r = _check("WEBVTT\n\n00:01.000 --> 00:02.000\nA\n   \nB", "vtt")
        self.assertIn("WHITESPACE_LINE", codes(r))
        self.assertEqual(len(r.cues), 1)

    def test_deterministic_large_cue_cap(self):
        with patch.object(sc, "MAX_CUES", 1):
            r = _check(SRT)
            self.assertEqual(len(r.cues), 1)
            self.assertIn("LIMIT", codes(r))

    def test_literal_arrow_is_legal_srt_text(self):
        self.assertNotIn("PAYLOAD_ARROW", codes(_check(SRT.replace("Hello!", "A --> B"))))

    def test_literal_arrow_is_invalid_vtt_text(self):
        self.assertIn("PAYLOAD_ARROW", codes(_check("WEBVTT\n\n00:01.000 --> 00:02.000\nA --> B\n", "vtt")))


class LintTests(unittest.TestCase):
    def test_zero_and_negative_duration(self):
        self.assertIn("DURATION", codes(_check(SRT.replace("00:00:03,000", "00:00:01,000"))))
        self.assertIn("DURATION", codes(_check(SRT.replace("00:00:03,000", "00:00:00,000"))))

    def test_order(self):
        self.assertIn("ORDER", codes(_check(SRT.replace("00:00:04,000", "00:00:00,000"))))

    def test_overlap(self):
        self.assertIn("OVERLAP", codes(_check(SRT.replace("00:00:04,000", "00:00:02,000"))))

    def test_nested_overlap(self):
        r = _check("1\n00:00:00,000 --> 00:00:09,000\nA\n\n2\n00:00:01,000 --> 00:00:02,000\nB\n\n3\n00:00:04,000 --> 00:00:05,000\nC")
        self.assertEqual(codes(r).count("OVERLAP"), 2)

    def test_touching_no_overlap(self):
        self.assertNotIn("OVERLAP", codes(_check(SRT.replace("00:00:04,000", "00:00:03,000"))))

    def test_overlap_ignore(self):
        self.assertNotIn("OVERLAP", codes(_check(SRT.replace("00:00:04,000", "00:00:02,000"), overlap="ignore")))

    def test_overlap_error(self):
        r = _check("WEBVTT\n\n00:01.000 --> 00:03.000\nA\n\n00:02.000 --> 00:04.000\nB\n", "vtt", overlap="error")
        self.assertTrue(any(f.code == "OVERLAP" and f.severity == "error" for f in r.findings))

    def test_reading_speed_and_short(self):
        r = _check(SRT.replace("00:00:03,000", "00:00:01,100"))
        self.assertIn("READING_SPEED", codes(r))
        self.assertIn("SHORT_CUE", codes(r))

    def test_long_and_media(self):
        r = _check(SRT.replace("00:00:06,000", "00:00:20,000"), media_ms=10_000)
        self.assertIn("LONG_CUE", codes(r))
        self.assertIn("PAST_MEDIA", codes(r))

    def test_markup_unescaped_and_unicode(self):
        self.assertEqual(sc.cps_count(("<b>A&amp;B</b>", "e\u0301", "你", " \t")), 5)

    def test_media_duration_exact_and_one_ms_over(self):
        self.assertNotIn("PAST_MEDIA", codes(_check(SRT, media_ms=6000)))
        self.assertIn("PAST_MEDIA", codes(_check(SRT, media_ms=5999)))

    def test_disabled_style_warnings(self):
        r = _check(SRT.replace("00:00:03,000", "00:00:01,001"), min_ms=0, max_ms=0, max_cps=0)
        self.assertEqual(r.findings, [])

    def test_index_sequence(self):
        self.assertIn("INDEX_SEQUENCE", codes(_check(SRT.replace("\n2\n", "\n3\n"))))


class CoverageTests(unittest.TestCase):
    def test_resegmented_track_same_coverage(self):
        src = _check(SRT)
        target = _check("WEBVTT\n\n00:01.000 --> 00:02.000\nHola\n\n00:02.000 --> 00:03.000\nAmigo\n\n00:04.000 --> 00:06.000\nAdios\n", "vtt")
        sc.compare(src, target)
        self.assertNotIn("COVERAGE_MISSING", codes(target))
        self.assertNotIn("COVERAGE_EXTRA", codes(target))

    def test_missing_and_extra_coverage(self):
        src = _check(SRT)
        target = _check(SRT.replace("00:00:04,000 --> 00:00:06,000", "00:00:07,000 --> 00:00:09,000"))
        sc.compare(src, target)
        self.assertIn("COVERAGE_MISSING", codes(target))
        self.assertIn("COVERAGE_EXTRA", codes(target))

    def test_empty_translation_does_not_cover(self):
        src = _check(SRT)
        target = _check(SRT.replace("Hello!", "<b> </b>"))
        sc.compare(src, target)
        self.assertIn("COVERAGE_MISSING", codes(target))

    def test_subtract_disjoint_and_bridge(self):
        self.assertEqual(sc.subtract([(0, 100), (200, 300)], [(50, 250)]), [(0, 50), (250, 300)])
        self.assertEqual(sc.subtract([(0, 100)], [(0, 10), (20, 40), (50, 120)]), [(10, 20), (40, 50)])

    def test_randomized_interval_subtraction_against_naive_reference(self):
        rng = random.Random(26)
        def to_intervals(points):
            out = []
            for n in sorted(points):
                if out and out[-1][1] == n:
                    out[-1] = (out[-1][0], n+1)
                else:
                    out.append((n,n+1))
            return out
        for _ in range(200):
            source = {i for i in range(100) if rng.random() < 0.7}
            target = {i for i in range(100) if rng.random() < 0.5}
            self.assertEqual(sc.subtract(to_intervals(source), to_intervals(target)), to_intervals(source-target))

    def test_exact_mismatch(self):
        src = _check(SRT)
        target = _check(SRT.replace("00:00:03,000", "00:00:03,200"))
        sc.compare(src, target, exact=True)
        self.assertIn("TEMPLATE_TIME", codes(target))

    def test_compare_invalid_warns(self):
        src = _check(SRT.replace("00:00:03,000", "bad"))
        target = _check(SRT)
        sc.compare(src, target)
        self.assertIn("COMPARE_INCOMPLETE", codes(target))

    def test_tolerance(self):
        src = _check(SRT)
        target = _check(SRT.replace("00:00:03,000", "00:00:02,950"))
        sc.compare(src, target, gap_ms=100)
        self.assertNotIn("COVERAGE_MISSING", codes(target))


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "subtitlecheck.py"), *map(str, args)],
                              text=True, capture_output=True)

    def test_valid_strict_no_mutation(self):
        path = ROOT / "examples" / "reference.srt"
        before = hashlib.sha256(path.read_bytes()).digest()
        p = self.run_cli(path, "--strict", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["reports"][0]["errors"], 0)
        self.assertEqual(before, hashlib.sha256(path.read_bytes()).digest())

    def test_broken_returns_one(self):
        p = self.run_cli(ROOT / "examples" / "broken.srt")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("MISSING_SEPARATOR", p.stdout)
        self.assertIn("DURATION", p.stdout)

    def test_bad_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.srt"
            p.write_bytes(b"\xff\xfe")
            result = self.run_cli(p)
            self.assertEqual(result.returncode, 2)
            self.assertIn("UTF-8", result.stderr)

    def test_warning_exit_policy(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "short.srt"
            p.write_text("1\n00:00:01,000 --> 00:00:01,100\nx\n")
            self.assertEqual(self.run_cli(p).returncode, 0)
            self.assertEqual(self.run_cli(p, "--strict").returncode, 1)

    def test_bad_extension_and_absent_path(self):
        self.assertEqual(self.run_cli(ROOT / "README.md").returncode, 2)
        result = self.run_cli(ROOT / "not-found.vtt")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Not a regular file", result.stderr)

    def test_media_duration_cli_precision(self):
        path = ROOT / "examples" / "reference.srt"
        self.assertEqual(self.run_cli(path, "--media-duration", "6").returncode, 0)
        self.assertEqual(self.run_cli(path, "--media-duration", "5.999").returncode, 1)
        self.assertEqual(self.run_cli(path, "--media-duration", "5.9999").returncode, 2)

    def test_multi_file_json_and_reference(self):
        path = ROOT / "examples" / "reference.srt"
        vtt = ROOT / "examples" / "resegmented.vtt"
        missing = ROOT / "examples" / "missing-translation.srt"
        report = self.run_cli("--reference", path, vtt, missing, "--json", "--strict")
        self.assertEqual(report.returncode, 1)
        data = json.loads(report.stdout)["reports"]
        self.assertEqual([r["cue_count"] for r in data], [2,3,1])
        self.assertEqual(data[0]["findings"], [])
        self.assertEqual(data[1]["findings"], [])
        self.assertEqual(data[2]["findings"][0]["code"], "COVERAGE_MISSING")

    def test_file_size_cap(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"oversized.srt"
            path.write_text(SRT)
            with patch.object(sc, "MAX_BYTES", 16):
                with self.assertRaisesRegex(ValueError, "exceeds"):
                    sc.load(path)

    def test_bad_options(self):
        self.assertEqual(self.run_cli(ROOT / "examples" / "reference.srt", "--max-cps", "NaN").returncode, 2)
        self.assertEqual(self.run_cli(ROOT / "examples" / "reference.srt", "--exact-template").returncode, 2)


if __name__ == "__main__":
    unittest.main()
