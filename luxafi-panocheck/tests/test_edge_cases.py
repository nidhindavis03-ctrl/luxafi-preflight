"""Malformed-input, image integrity, resource-limit and entry-point regressions."""
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from panocheck import read_config, validate, Image


class EdgeCases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("a.jpg", "b.jpg"):
            if Image:
                Image.new("RGB", (400, 200), "navy").save(self.root / name)
            else:
                (self.root / name).write_bytes(b"placeholder")

    def check(self, config):
        return validate(config, self.root, check_images=Image is not None)

    def codes(self, config):
        return {f["code"] for f in self.check(config)["findings"]}

    def cli(self, config, *args, raw=False):
        path = self.root / "config.json"
        path.write_bytes(config if raw else json.dumps(config).encode())
        return subprocess.run([sys.executable, "panocheck.py", str(path), *args],
                              capture_output=True, text=True)

    def test_malformed_inputs_exit_2(self):
        for data in (b'{"x":', b'{"x": {"a":1,"a":2}}', b'{"x": NaN}', b'\xff', b'[]'):
            with self.subTest(data=data):
                r = self.cli(data, "--json", raw=True)
                self.assertEqual(r.returncode, 2)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual(r.stdout, "")

    def test_json_bom_crlf(self):
        p = self.root / "tour.json"
        p.write_bytes(b'\xef\xbb\xbf{\r\n"panorama":"a.jpg"\r\n}')
        self.assertEqual(self.check(read_config(p))["errors"], 0)

    def test_config_size_limit(self):
        p = self.root / "tour.json"
        p.write_text('{"panorama":"a.jpg"}')
        with patch("panocheck.MAX_CONFIG_BYTES", 10):
            with self.assertRaisesRegex(ValueError, "input limit"):
                read_config(p)

    def test_missing_and_outside_viewer_dir(self):
        for folder in ("missing-directory", ".."):
            with self.subTest(folder=folder):
                with self.assertRaises(ValueError):
                    validate({"panorama":"a.jpg"}, self.root, viewer_dir=folder)

    def test_cli_invalid_max_width(self):
        r = self.cli({"panorama":"a.jpg"}, "--max-panorama-width", "0")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)

    def test_encoded_and_root_relative_escape(self):
        for value in ("%2e%2e%2fx.jpg", "/../x.jpg"):
            with self.subTest(value=value):
                self.assertIn("outside-root", self.codes({"panorama":value}))

    def test_asset_controls_rejected(self):
        for value in ("a\n.jpg", "a%00.jpg", "a%0a.jpg", "a%ff.jpg"):
            with self.subTest(value=value):
                self.assertIn("invalid-asset-path", self.codes({"panorama":value}))

    def test_symlink_loop_does_not_crash(self):
        try:
            (self.root/"link.jpg").symlink_to("link.jpg")
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.assertIn("invalid-asset-path", self.codes({"panorama":"link.jpg"}))

    def test_nested_symlink_loop_is_invalid(self):
        try:
            (self.root / "loop").symlink_to("loop", target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.assertIn("invalid-asset-path", self.codes({"panorama":"loop/a.jpg"}))

    def test_missing_child_of_valid_directory_link_is_not_resolution_error(self):
        target = self.root / "real-directory"
        target.mkdir()
        try:
            (self.root / "directory-link").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks unavailable")
        codes = self.codes({"panorama":"directory-link/missing.jpg"})
        self.assertIn("asset-not-found", codes)
        self.assertNotIn("invalid-asset-path", codes)

    def test_missing_regular_file_is_not_resolution_error(self):
        self.assertIn("asset-not-found", self.codes({"panorama":"missing.jpg"}))
        self.assertNotIn("invalid-asset-path", self.codes({"panorama":"missing.jpg"}))

    def test_without_pillow_image_warning_is_retained(self):
        with patch("panocheck.Image", None):
            report = validate({"panorama":"a.jpg"}, self.root, check_images=True)
        self.assertIn("image-check-unavailable", {f["code"] for f in report["findings"]})
        self.assertEqual(report["errors"], 0)

    def test_empty_and_nonstring_assets(self):
        (self.root/"empty.jpg").touch()
        self.assertIn("empty-asset", self.codes({"panorama":"empty.jpg"}))
        for value in (None, [], {}, "", " "):
            with self.subTest(value=value):
                self.assertIn("missing-asset-reference", self.codes({"panorama":value}))

    def test_invalid_dynamic_does_not_skip_missing_asset(self):
        self.assertTrue({"invalid-dynamic", "asset-not-found"} <= self.codes(
            {"dynamic":"false","panorama":"absent.jpg"}))

    def test_invalid_base_path_on_dynamic_video(self):
        self.assertIn("invalid-base-path", self.codes({"dynamic":True, "basePath":[]}))

    def test_malformed_multires_base_url(self):
        sc = {"type":"multires", "multiRes":{"path":"/%l/%s%y_%x","extension":"jpg",
            "tileResolution":64,"maxLevel":1,"cubeResolution":64,"basePath":"http://["}}
        self.assertIn("invalid-base-path", self.codes(sc))

    def test_unrepresentable_angular_ratio(self):
        for haov, vaov in ((360, 5e-324), (5e-324, 180)):
            with self.subTest(haov=haov, vaov=vaov):
                self.assertIn("invalid-angular-extent", self.codes(
                    {"panorama":"a.jpg","haov":haov,"vaov":vaov}))

    def test_fov_and_numeric_bounds(self):
        for name in ("hfov","minHfov","maxHfov"):
            for value in (0,-1,180,181,True,"60",float("inf")):
                with self.subTest(name=name,value=value):
                    self.assertTrue({"invalid-fov","invalid-number"} & self.codes({"panorama":"a.jpg",name:value}))
        self.assertIn("invalid-fov-range", self.codes({"panorama":"a.jpg","minHfov":120,"maxHfov":60}))
        self.assertIn("initial-fov-outside-range", self.codes({"panorama":"a.jpg","hfov":45,"minHfov":50}))

    def test_multires_ignored_min_fov(self):
        sc = {"type":"multires","multiRes":{"path":"/%l/%s%y_%x","extension":"jpg",
            "tileResolution":64,"maxLevel":1,"cubeResolution":64,"missingTiles":"example"},
            "minHfov":90,"maxHfov":60,"hfov":50}
        self.assertNotIn("invalid-fov-range", self.codes(sc))
        self.assertNotIn("initial-fov-outside-range", self.codes(sc))
        sc["multiResMinHfov"] = True
        self.assertIn("invalid-fov-range", self.codes(sc))

    def test_negative_fade_and_bad_vertical_offset(self):
        self.assertTrue({"invalid-fade-duration","invalid-vertical-offset"} <= self.codes(
            {"panorama":"a.jpg","sceneFadeDuration":-1,"vOffset":95}))

    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_truncated_jpeg_header_verifies_but_pixels_fail(self):
        p = self.root / "a.jpg"
        p.write_bytes(p.read_bytes()[:-2])
        with Image.open(p) as im:
            im.verify()
        self.assertIn("invalid-image",self.codes({"panorama":"a.jpg"}))

    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_decode_per_image_budget(self):
        with patch("panocheck.MAX_DECODE_PIXELS",1000):
            r = self.check({"panorama":"a.jpg","preview":"b.jpg"})
        self.assertEqual(r["errors"],0)
        self.assertFalse(r["assets"]["a.jpg"]["pixel_decode"])
        self.assertEqual(sum(f["code"]=="image-decode-limit" for f in r["findings"]),1)

    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_decode_aggregate_budget(self):
        with patch("panocheck.MAX_TOTAL_DECODE_PIXELS",80_000):
            r = self.check({"panorama":"a.jpg","preview":"b.jpg"})
        self.assertTrue(r["assets"]["a.jpg"]["pixel_decode"])
        self.assertFalse(r["assets"]["b.jpg"]["pixel_decode"])
        self.assertIn("image-decode-limit",[f["code"] for f in r["findings"]])

    def test_global_asset_reference_budget(self):
        with patch("panocheck.MAX_ASSET_CHECKS",1):
            r = self.check({"panorama":"a.jpg","preview":"b.jpg"})
        self.assertIn("asset-scan-limit",[f["code"] for f in r["findings"]])
        self.assertEqual(set(r["assets"]),{"a.jpg"})

    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_multires_edge_tile_dimensions(self):
        sc = {"type":"multires","multiRes":{"path":"/%l/%s%y_%x","extension":"jpg",
            "tileResolution":64,"maxLevel":2,"cubeResolution":96}}
        for level, side in ((1,48),(2,96)):
            folder = self.root / str(level)
            folder.mkdir()
            n = (side+63)//64
            for face in "frblud":
                for y in range(n):
                    for x in range(n):
                        Image.new("RGB",(min(64,side-64*x),min(64,side-64*y))).save(folder/f"{face}{y}_{x}.jpg")
        self.assertEqual(self.check(sc)["errors"],0)
        Image.new("RGB",(64,64)).save(self.root/"2/f1_1.jpg")
        self.assertIn("tile-size-mismatch",self.codes(sc))

    def test_bad_hotspot_types_and_ids(self):
        self.assertIn("invalid-hotspots",self.codes({"panorama":"a.jpg","hotSpots":{}}))
        bad = {"type":"info","pitch":0,"yaw":0,"id":[]}
        dup = {"type":"info","pitch":0,"yaw":0,"id":"same"}
        self.assertTrue({"invalid-hotspot","invalid-hotspot-id","duplicate-hotspot-id"} <= self.codes(
            {"panorama":"a.jpg","hotSpots":[None,bad,dup,dup]}))

    def test_strict_warning_exit_and_paths_only(self):
        cfg = {"panorama":"https://example.test/remote.jpg"}
        self.assertEqual(self.cli(cfg).returncode,0)
        self.assertEqual(self.cli(cfg,"--strict").returncode,1)
        (self.root/"bad.jpg").write_bytes(b"not really an image")
        self.assertEqual(self.cli({"panorama":"bad.jpg"},"--paths-only","--strict").returncode,0)

    def test_escaped_surrogate_reports_without_traceback(self):
        cfg = {"default":{"firstScene":"\ud800"},"scenes":{"\ud800":None}}
        for flags in ((),("--json",)):
            with self.subTest(flags=flags):
                r = self.cli(cfg,*flags)
                self.assertEqual(r.returncode,1)
                self.assertNotIn("Traceback",r.stderr)

    def test_shipped_cli_examples(self):
        for name,code in (("valid",0),("broken",1)):
            with self.subTest(name=name):
                flags = [] if Image is not None else ["--paths-only"]
                r = subprocess.run([sys.executable,"panocheck.py",f"examples/{name}/tour.json","--json","--strict",*flags],
                                   capture_output=True,text=True)
                self.assertEqual(r.returncode,code)
                self.assertIsInstance(json.loads(r.stdout)["findings"],list)

    def test_seeded_malformed_scene_matrix(self):
        # Deterministic mixed-type configs; one stress test, not a formal fuzzing claim.
        rng = random.Random(481)
        values = [None, True, False, -1, 0, 90, "", "a.jpg", "http://[",
                  [], {}, {"type":"info"}, [None]*6]
        keys = ["type","basePath","dynamic","panorama","cubeMap","multiRes","preview",
                "pitch","minPitch","maxPitch","yaw","minYaw","maxYaw","hfov","minHfov",
                "maxHfov","haov","vaov","vOffset","sceneFadeDuration","hotSpots"]
        for _ in range(300):
            cfg = {k:rng.choice(values) for k in rng.sample(keys,rng.randint(1,12))}
            result = validate(cfg,self.root,check_images=False)
            self.assertIsInstance(result["errors"],int)
            self.assertEqual(result, validate(cfg,self.root,check_images=False))
