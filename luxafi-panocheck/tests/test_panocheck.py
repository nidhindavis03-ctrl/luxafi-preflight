import json, subprocess, sys, tempfile, unittest
from pathlib import Path
from panocheck import read_config, validate, Image
def spot(to):return {"type":"scene","sceneId":to,"pitch":0,"yaw":0}
def scene(image,spots=None):return {"panorama":image,"hotSpots":spots or []}
def tour(scenes,first="a"):return {"default":{"firstScene":first},"scenes":scenes}
class TestPanoCheck(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name)
        for f in ("a.jpg","b.jpg","c.jpg"):
            if Image:Image.new("RGB",(400,200),"navy").save(self.p/f)
            else:(self.p/f).write_bytes(b"placeholder")
    def check(self,c):return validate(c,self.p,check_images=Image is not None)
    def codes(self,c):return {i["code"] for i in self.check(c)["findings"]}
    def test_connected(self):
        r=self.check(tour({"a":scene("a.jpg",[spot("b")]),"b":scene("b.jpg",[spot("a")])}))
        self.assertEqual((r["errors"],r["warnings"],r["static_links"]),(0,0,2))
    def test_missing_image_and_target(self):
        self.assertTrue({"asset-not-found","broken-hotspot"}<=self.codes(tour({"a":scene("bad.jpg",[spot("gone")])})))
    def test_graph(self):
        self.assertTrue({"unreachable-scene","no-return-path"}<=self.codes(tour({"a":scene("a.jpg",[spot("b")]),"b":scene("b.jpg"),"c":scene("c.jpg")})))
    def test_invalid_start(self):self.assertIn("invalid-first-scene",self.codes(tour({"a":scene("a.jpg")},"wrong")))
    def test_path_escape(self):self.assertIn("outside-root",self.codes(tour({"a":scene("../x.jpg")})))
    def test_non_numeric(self):
        a=spot("a");a["pitch"]="0";self.assertIn("invalid-hotspot-coordinate", self.codes(tour({"a":scene("a.jpg",[a])})))
    def test_external(self):self.assertIn("external-asset",self.codes(tour({"a":scene("https://example.test/a.jpg")})))
    def test_cubemap(self):self.assertIn("invalid-cubemap",self.codes(tour({"a":{"type":"cubemap","cubeMap":[]}})))
    def test_duplicate_key(self):
        p=self.p/"config.json";p.write_text('{"scenes": {}, "scenes":{}}')
        with self.assertRaises(ValueError):read_config(p)
    def test_base_path(self):
        (self.p/"assets").mkdir();(self.p/"a.jpg").rename(self.p/"assets/a.jpg")
        r=self.check(tour({"a":{"basePath":"/assets/","panorama":"a.jpg"}}))
        self.assertEqual(r["errors"],0)
    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_ratio_and_damage(self):
        Image.new("RGB",(100,100)).save(self.p/"square.png")
        self.assertIn("panorama-ratio",self.codes(tour({"a":scene("square.png")})))
        (self.p/"bad.png").write_bytes(b"broken")
        self.assertIn("invalid-image",self.codes(tour({"a":scene("bad.png")})))
    def test_symlink_escapes_root(self):
        with tempfile.TemporaryDirectory() as outside:
            secret=Path(outside)/"outside.jpg";secret.write_bytes(b"private")
            try:(self.p/"linked.jpg").symlink_to(secret)
            except OSError:self.skipTest("Symlinks unavailable")
            self.assertIn("outside-root",self.codes(tour({"a":scene("linked.jpg")})))
    def test_partial_panorama(self):
        if Image:
            Image.new("RGB",(200,100)).save(self.p/"a.jpg")
            Image.new("RGB",(100,100)).save(self.p/"square.png")
        sc={"panorama":"square.png","haov":90}
        if Image:self.assertNotIn("panorama-ratio",self.codes(tour({"a":sc})))
    def test_paths_only(self):
        r=validate(tour({"a":scene("a.jpg")}),self.p,check_images=False)
        self.assertEqual(r["errors"],0);self.assertNotIn("width",r["assets"]["a.jpg"])
    def test_invalid_scene_types(self):
        self.assertIn("invalid-scene",self.codes(tour({"a":None})))
        self.assertIn("invalid-scenes",self.codes({"default":{},"scenes":[]}))
    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_texture_budget(self):
        r=validate(tour({"a":scene("a.jpg")}),self.p,max_panorama_width=300)
        self.assertIn("mobile-texture-risk",[x["code"] for x in r["findings"]])
    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_multires_complete_and_missing(self):
        mr={"type":"multires","multiRes":{"path":"/%l/%s%y_%x","extension":"jpg","tileResolution":64,"maxLevel":2,"cubeResolution":128}}
        for level,n in ((1,1),(2,2)):
            folder=self.p/str(level);folder.mkdir()
            for face in "frblud":
                for y in range(n):
                    for x in range(n):
                        Image.new("RGB",(64,64),"navy").save(folder/f"{face}{y}_{x}.jpg")
        r=self.check(mr)
        self.assertEqual((r["errors"],r["warnings"],len(r["assets"])),(0,0,30))
        (self.p/"2/f1_1.jpg").unlink()
        self.assertIn("asset-not-found",self.codes(mr))
        Image.new("RGB",(63,64)).save(self.p/"2/f1_1.jpg")
        self.assertIn("tile-size-mismatch",self.codes(mr))
    def test_multires_metadata(self):
        sc={"type":"multires","multiRes":{"path":"/%l/%s%y_%x","extension":"jpg","tileResolution":64,"maxLevel":1,"cubeResolution":256}}
        self.assertIn("pyramid-level-mismatch",self.codes(sc))
    def test_partial_tiles_skipped(self):
        sc={"type":"multires","multiRes":{"path":"/%l/%s%y_%x","extension":"jpg","tileResolution":64,"maxLevel":2,"cubeResolution":128,"missingTiles":"encoded"}}
        r=self.check(sc)
        self.assertEqual(r["errors"],0)
        self.assertIn("partial-pyramid",[x["code"] for x in r["findings"]])
    @unittest.skipUnless(Image,"Pillow unavailable")
    def test_partial_panorama_extent_ratio(self):
        Image.new("RGB",(800,200)).save(self.p/"partial.png")
        correct={"panorama":"partial.png","haov":360,"vaov":90}
        wrong={"panorama":"partial.png","haov":360,"vaov":180}
        self.assertNotIn("angular-extent-ratio",self.codes(correct))
        self.assertIn("angular-extent-ratio",self.codes(wrong))
    def test_out_of_range_extents(self):
        self.assertIn("invalid-angular-extent",self.codes({"panorama":"a.jpg","haov":0}))
    def test_reversed_pitch_range(self):
        self.assertIn("invalid-pitch-range",self.codes({"panorama":"a.jpg","minPitch":30,"maxPitch":-30}))
    def test_cli_exit_json(self):
        p=self.p/"config.json";p.write_text(json.dumps(tour({"a":scene("absent.jpg")})))
        r=subprocess.run([sys.executable,"panocheck.py",str(p),"--json"],capture_output=True,text=True)
        self.assertEqual(r.returncode,1);self.assertEqual(json.loads(r.stdout)["errors"],1)
if __name__=="__main__":unittest.main()
