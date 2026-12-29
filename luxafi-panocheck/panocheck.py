#!/usr/bin/env python3
"""Read-only Pannellum tour package preflight."""
from __future__ import annotations
import argparse
import json
import math
import stat
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit
from collections import deque
import warnings

VERSION = "0.4.1"
MAX_CONFIG_BYTES = 8 * 1024 * 1024
MAX_ASSET_CHECKS = 20_000
MAX_DECODE_PIXELS = 40_000_000
MAX_TOTAL_DECODE_PIXELS = 250_000_000
try:
    from PIL import Image
except ImportError:
    Image = None

def number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False

def unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key: {key}")
        obj[key] = value
    return obj

def read_config(path):
    if not path.is_file():
        raise ValueError("Tour config is not a regular file.")
    with path.open("rb") as stream:
        data = stream.read(MAX_CONFIG_BYTES + 1)
    if len(data) > MAX_CONFIG_BYTES:
        raise ValueError("Tour JSON exceeds the 8 MiB input limit.")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_pairs,
                      parse_constant=lambda v: (_ for _ in ()).throw(ValueError(f"Invalid JSON number: {v}")))

def validate(config, root, viewer_dir=".", *, check_images=True, max_panorama_width=8192):
    root = Path(root).resolve()
    viewer = (root / viewer_dir).resolve()
    if not viewer.is_relative_to(root):
        raise ValueError("Viewer folder must be inside the deployment root.")
    if not root.is_dir():
        raise ValueError("Deployment root is not a directory.")
    if not viewer.is_dir():
        raise ValueError("Viewer folder is not a directory.")
    if type(max_panorama_width) is not int or max_panorama_width <= 0:
        raise ValueError("Maximum panorama width must be a positive integer.")
    findings = []
    assets = {}
    asset_checks = 0
    decoded_pixels = 0
    decode_limit_reported = False
    def printable(value):
        return str(value).encode("utf-8", "backslashreplace").decode("utf-8")
    def add(severity, code, location, detail):
        findings.append(dict(severity=severity, code=code, location=printable(location), detail=printable(detail)))
    def asset(value, base, loc, projection=None, partial=False, expected_size=None, angular_ratio=None):
        nonlocal asset_checks, decoded_pixels, decode_limit_reported
        asset_checks += 1
        if asset_checks > MAX_ASSET_CHECKS:
            if asset_checks == MAX_ASSET_CHECKS + 1:
                add("warning","asset-scan-limit",".",f"More than {MAX_ASSET_CHECKS:,} references; remaining assets not checked.")
            return
        if not isinstance(value,str) or not value.strip():
            add("error","missing-asset-reference",loc,"Expected a nonempty image path.");return
        if not isinstance(base,str):
            add("error","invalid-base-path",loc,"basePath must be a string.");return
        try:
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in value+base):
                add("error","invalid-asset-path",loc,"Control characters are not permitted in asset URLs.");return
            raw = urlsplit(value)
            base_url = urlsplit(base)
            if raw.scheme or raw.netloc or base_url.scheme or base_url.netloc:
                add("warning","external-asset",loc,"External image not fetched by offline checker.");return
            # Pannellum basePath is a prefix; normalize as a directory for local checks.
            path = unquote(raw.path, errors="strict")
            base_path = unquote(base_url.path, errors="strict")
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in path+base_path):
                add("error","invalid-asset-path",loc,"Encoded control characters are not permitted in asset paths.");return
            if "\\" in path or "\\" in base_path:
                add("warning","non-url-path",loc,"Use forward slashes in browser asset paths.");return
            start = root if base_path.startswith("/") else viewer
            base_dir = start/base_path.lstrip("/")
            unresolved = (root/path.lstrip("/")) if path.startswith("/") else (base_dir/path)
            target = unresolved.resolve()
            if not target.is_relative_to(root):
                add("error","outside-root",loc,"Path resolves outside the deployment root.");return
            rel=target.relative_to(root).as_posix()
            # stat() preserves resolution errors (e.g. ELOOP). Newer pathlib
            # is_file() suppresses these and otherwise labels symlink loops as missing.
            try:
                info_stat = target.stat()
            except (FileNotFoundError, NotADirectoryError):
                # Windows can report a missing nested path for a cyclic directory
                # link. Inspect the original link components before classifying it
                # as an ordinary missing file. Valid links with missing children
                # still receive asset-not-found.
                for component in (unresolved, *unresolved.parents):
                    if component == root or not component.is_relative_to(root):
                        break
                    if component.is_symlink():
                        try:
                            component.stat()
                        except OSError:
                            add("error","invalid-asset-path",loc,"Could not resolve local asset path.");return
                add("error","asset-not-found",loc,f"Missing local asset: {rel}");return
            if not stat.S_ISREG(info_stat.st_mode):
                add("error","asset-not-found",loc,f"Missing local asset: {rel}");return
            if info_stat.st_size==0:
                add("error","empty-asset",loc,f"Empty image: {rel}");return
            if rel not in assets:
                assets[rel]={"bytes":info_stat.st_size}
                if check_images and Image is not None:
                    try:
                        with warnings.catch_warnings():
                            warnings.simplefilter("error", Image.DecompressionBombWarning)
                            with Image.open(target) as im:
                                w,h=im.size
                                im.verify()
                            # verify() alone can miss truncated pixel data (notably JPEG).
                            # Bound full decoding by per-image and aggregate pixel budgets.
                            pixels = w*h
                            if pixels <= MAX_DECODE_PIXELS and decoded_pixels + pixels <= MAX_TOTAL_DECODE_PIXELS:
                                decoded_pixels += pixels
                                with Image.open(target) as im:
                                    im.load()
                                assets[rel]["pixel_decode"] = True
                            else:
                                assets[rel]["pixel_decode"] = False
                                if not decode_limit_reported:
                                    add("warning","image-decode-limit",loc,"Pixel decode budget exceeded; some images received header checks only.")
                                    decode_limit_reported=True
                            assets[rel].update(width=w,height=h)
                    except (OSError,ValueError,SyntaxError,OverflowError,Image.DecompressionBombError,Image.DecompressionBombWarning):
                        assets[rel]["invalid"]=True
            info=assets[rel]
            if info.get("invalid"):
                add("error","invalid-image",loc,f"Unreadable or oversized image: {rel}");return
            w,h=info.get("width"),info.get("height")
            if w and h and projection=="equirectangular" and not partial and abs(w/h-2)>0.05:
                add("warning","panorama-ratio",loc,f"{rel}: {w}×{h}; full spherical image normally uses 2:1. Review partial panorama/XMP.")
            if w and h and projection=="equirectangular" and angular_ratio is not None and abs((w/h)/angular_ratio-1)>0.05:
                add("warning","angular-extent-ratio",loc,f"{rel}: image ratio {w/h:.3f} differs from declared angular coverage ratio {angular_ratio:.3f}; check projection, cropping and XMP.")
            if w and h and projection=="equirectangular" and w>max_panorama_width:
                add("warning","mobile-texture-risk",loc,f"{rel}: width {w} exceeds configured {max_panorama_width}px limit; test on target devices or use tiled panorama.")
            if w and h and expected_size is not None and (w,h)!=expected_size:
                add("error","tile-size-mismatch",loc,f"{rel}: {w}×{h}, expected {expected_size[0]}×{expected_size[1]} from pyramid metadata.")
            if w and h and projection=="cubemap" and w!=h:
                add("warning","cube-face-ratio",loc,f"{rel}: cube face is not square ({w}×{h}).")
        except (OSError,ValueError,RuntimeError):
            add("error","invalid-asset-path",loc,"Could not resolve local asset path.")
    if not isinstance(config,dict):
        raise ValueError("Top-level config must be an object.")
    default=config.get("default",{})
    if "scenes" in config:
        scene_data=config["scenes"]
        if not isinstance(default,dict):add("error","invalid-default","default","Expected an object.");default={}
        if not isinstance(scene_data,dict) or not scene_data:
            add("error","invalid-scenes","scenes","Expected a nonempty scene map.");scene_data={}
        first=default.get("firstScene")
        if not isinstance(first,str) or first not in scene_data:
            add("error","invalid-first-scene","default.firstScene","Choose a firstScene ID present in scenes.");first=None
    else:
        scene_data={"panorama":config}; default={};first="panorama"
    graph={sid:set() for sid in scene_data}
    if check_images and Image is None:
        add("warning","image-check-unavailable",".","Install Pillow for image header verification; paths still checked.")
    for sid,raw in scene_data.items():
        loc=f"scenes.{sid}"
        if not isinstance(raw,dict):add("error","invalid-scene",loc,"Expected scene settings object.");continue
        sc={**default,**raw}
        kind=sc.get("type","equirectangular")
        base=sc.get("basePath","")
        if not isinstance(base,str):
            add("error","invalid-base-path",loc+".basePath","basePath must be a string.")
        dynamic=sc.get("dynamic",False)
        if type(dynamic) is not bool:
            add("error","invalid-dynamic",loc+".dynamic","dynamic must be boolean when supplied.")
            dynamic=False
        # For full-size check, default assume full image; XMP can mark legitimate partials, so warning only.
        partial_explicit=any(sc.get(k) is not None for k in ("haov","vaov","vOffset"))
        if kind=="equirectangular":
            if dynamic:
                add("warning","dynamic-scene",loc,"Dynamic media is not verified as a still image.")
            else:
                haov,vaov=sc.get("haov",360),sc.get("vaov",180)
                if not number(haov) or not 0<haov<=360 or not number(vaov) or not 0<vaov<=180:
                    add("error","invalid-angular-extent",loc,"haov must be within (0,360] and vaov within (0,180].");ar=None
                else:
                    ar=haov/vaov if partial_explicit else None
                    if ar is not None and (not math.isfinite(ar) or ar<=0):
                        add("error","invalid-angular-extent",loc,"Angular coverage ratio cannot be represented safely.");ar=None
                asset(sc.get("panorama"),base,loc+".panorama",kind,partial_explicit,angular_ratio=ar)
        elif kind=="cubemap":
            faces=sc.get("cubeMap")
            if not isinstance(faces,list) or len(faces)!=6:
                add("error","invalid-cubemap",loc+".cubeMap","Provide six cube face paths.")
            else:
                for idx,face in enumerate(faces):
                    if face=="null" or face is None:
                        add("warning","missing-cube-face",f"{loc}.cubeMap[{idx}]","Partial cubemap face omitted.")
                    else:asset(face,base,f"{loc}.cubeMap[{idx}]",kind)
        elif kind=="multires":
            mr=sc.get("multiRes")
            ml=loc+".multiRes"
            if not isinstance(mr,dict):
                add("error","invalid-multires",ml,"Expected multiresolution settings object.")
            else:
                tile,levels,cube=(mr.get(v) for v in ("tileResolution","maxLevel","cubeResolution"))
                pattern=mr.get("path");ext=mr.get("extension")
                sane=all(type(v) is int and 0<v<=65536 for v in (tile,levels,cube)) and levels<=20
                templated=isinstance(pattern,str) and all(token in pattern for token in ("%l","%s","%x","%y"))
                ext_ok=isinstance(ext,str) and ext.lower() in ("jpg","jpeg","png","webp")
                if not sane:
                    add("error","invalid-tile-metadata",ml,"Tile size, cube size and level count must be positive bounded integers.")
                if not templated or not ext_ok:
                    add("error","invalid-tile-pattern",ml,"Expected level, face, x, y tokens and supported extension.")
                if sane and templated and ext_ok:
                    if tile>cube:
                        add("warning","tile-larger-than-cube",ml,"Tile resolution is greater than full cube face resolution.")
                    dims=[]
                    for level in range(1,levels+1):
                        side=cube//(2**(levels-level))
                        if side<=0:
                            add("error","invalid-pyramid-level",ml,"Lowest level has zero pixels.");break
                        dims.append((level,side,math.ceil(side/tile)))
                    if dims and dims[0][2]>1:
                        add("error","pyramid-level-mismatch",ml,"Lowest level requires more than one tile per face; compare generator settings.")
                    if mr.get("missingTiles"):
                        add("warning","partial-pyramid",ml,"Declared missing tiles are not decoded; full tile check skipped to avoid false positives.")
                    elif sum(6*n*n for _,_,n in dims)>3000:
                        add("warning","tile-scan-limit",ml,"Over 3,000 tiles; full tile verification skipped in this version.")
                    elif dims:
                        sub=mr.get("basePath","")
                        if not isinstance(sub,str) or not isinstance(base,str):
                            add("error","invalid-base-path",ml,"Tile basePath must be a string.")
                        else:
                            try:
                                sub_url=urlsplit(sub)
                                urlsplit(base)
                            except ValueError:
                                add("error","invalid-base-path",ml,"Tile basePath is not a valid URL.")
                                continue
                            if any(ord(ch) < 32 or ord(ch) == 127 for ch in base+sub):
                                add("error","invalid-base-path",ml,"Tile basePath contains control characters.")
                                continue
                            parts=(base.rstrip("/")+"/"+sub.lstrip("/")) if base and sub and not sub.startswith("/") and not sub_url.scheme else sub or base
                            if not isinstance(parts,str):parts=""
                            for level,side,n in dims:
                                for face in "frblud":
                                    for y in range(n):
                                        for x in range(n):
                                            rel=pattern.replace("%l",str(level)).replace("%s",face).replace("%x",str(x)).replace("%y",str(y)).lstrip("/")+"."+ext
                                            sz=(min(tile,side-x*tile),min(tile,side-y*tile))
                                            asset(rel,parts,ml+f".tile[{level},{face},{x},{y}]",expected_size=sz)
                            if mr.get("fallbackPath"):
                                fb=mr["fallbackPath"]
                                if isinstance(fb,str) and "%s" in fb:
                                    for face in "frblud":asset(fb.replace("%s",face).lstrip("/")+"."+ext,parts,ml+".fallback")
                                else:add("warning","invalid-fallback-pattern",ml,"Expected face token in fallback path.")
        else:add("error","invalid-projection",loc+".type","Unknown Pannellum projection.")
        if sc.get("preview") is not None:asset(sc["preview"],base,loc+".preview")
        for name in ("pitch","minPitch","maxPitch"):
            if name in sc and (not number(sc[name]) or not -90<=sc[name]<=90):
                add("error","invalid-pitch",loc+"."+name,"Pitch must be a finite number between -90 and 90.")
        for name in ("yaw","minYaw","maxYaw","northOffset","hfov","minHfov","maxHfov","sceneFadeDuration","vOffset"):
            if name in sc and not number(sc[name]):add("error","invalid-number",loc+"."+name,"Expected finite numeric setting.")
        pitches=(sc.get("minPitch"),sc.get("maxPitch"))
        if number(pitches[0]) and number(pitches[1]) and pitches[0]>pitches[1]:add("error","invalid-pitch-range",loc,"minPitch is greater than maxPitch.")
        if number(sc.get("pitch")) and number(pitches[0]) and number(pitches[1]) and not pitches[0]<=sc["pitch"]<=pitches[1]:add("warning","initial-pitch-outside-range",loc,"Initial pitch lies outside declared range; verify viewer behavior.")
        for name in ("hfov","minHfov","maxHfov"):
            if number(sc.get(name)) and not 0 < sc[name] < 180:
                add("error","invalid-fov",loc+"."+name,"Horizontal field of view must be between 0 and 180 degrees (exclusive).")
        if number(sc.get("sceneFadeDuration")) and sc["sceneFadeDuration"]<0:
            add("error","invalid-fade-duration",loc+".sceneFadeDuration","Fade duration cannot be negative.")
        if number(sc.get("vOffset")) and not -90<=sc["vOffset"]<=90:
            add("error","invalid-vertical-offset",loc+".vOffset","Vertical offset must be between -90 and 90 degrees.")
        vals=(sc.get("minHfov"),sc.get("maxHfov"))
        min_applies=kind!="multires" or sc.get("multiResMinHfov") is True
        if min_applies and number(vals[0]) and number(vals[1]) and vals[0]>vals[1]:
            add("error","invalid-fov-range",loc,"minHfov is greater than maxHfov.")
        if number(sc.get("hfov")) and ((min_applies and number(vals[0]) and sc["hfov"]<vals[0]) or (number(vals[1]) and sc["hfov"]>vals[1])):
            add("warning","initial-fov-outside-range",loc,"Initial horizontal field of view lies outside a declared limit; verify viewer behavior.")
        hs=sc.get("hotSpots",[])
        if not isinstance(hs,list):add("error","invalid-hotspots",loc+".hotSpots","Expected an array.");continue
        used_ids=set()
        for idx,h in enumerate(hs):
            hl=f"{loc}.hotSpots[{idx}]"
            if not isinstance(h,dict):add("error","invalid-hotspot",hl,"Expected a hotspot object.");continue
            for name in ("pitch","yaw"):
                if not number(h.get(name)):
                    add("error","invalid-hotspot-coordinate",hl+"."+name,"Expected finite numeric coordinate.")
            if number(h.get("pitch")) and abs(h["pitch"])>90:
                add("error","invalid-hotspot-pitch",hl+".pitch","Pitch outside -90 to 90 degrees.")
            if h.get("id") is not None:
                hid=h["id"]
                if not isinstance(hid,str):add("warning","invalid-hotspot-id",hl,"Hotspot ID should be a string.")
                elif hid in used_ids:add("warning","duplicate-hotspot-id",hl,"Duplicate hotspot ID in scene.")
                else:used_ids.add(hid)
            if h.get("type")=="scene":
                dest=h.get("sceneId")
                if not isinstance(dest,str) or dest not in scene_data:
                    add("error","broken-hotspot",hl+".sceneId","Scene target is absent from the tour.")
                else:graph[sid].add(dest)
            elif h.get("type")!="info":
                add("warning","unknown-hotspot-type",hl,"Not a standard scene or info hotspot.")
    def reachable(edges,start):
        seen={start};queue=deque([start])
        while queue:
            for dest in edges[queue.popleft()]-seen:seen.add(dest);queue.append(dest)
        return seen
    if first is not None and first in graph:
        seen=reachable(graph,first)
        reverse={sid:set() for sid in graph}
        for src,dests in graph.items():
            for dest in dests:reverse[dest].add(src)
        returns=reachable(reverse,first)
        for sid in sorted(set(graph)-seen):
            add("warning","unreachable-scene",f"scenes.{sid}","No static hotspot route from the first scene.")
        for sid in sorted(seen-returns):
            add("warning","no-return-path",f"scenes.{sid}","No static hotspot route back to the first scene.")
    findings.sort(key=lambda x:(x["severity"]!="error",x["location"],x["code"]))
    return {"version":VERSION,"first_scene":first,"scenes":len(graph),"static_links":sum(map(len,graph.values())),
            "assets":assets,"errors":sum(x["severity"]=="error" for x in findings),
            "warnings":sum(x["severity"]=="warning" for x in findings),"findings":findings}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("config",type=Path)
    p.add_argument("--root",type=Path,help="Deployment root; defaults to config parent")
    p.add_argument("--viewer-dir",default=".",help="Viewer HTML's directory relative to root")
    p.add_argument("--json",action="store_true")
    p.add_argument("--strict",action="store_true")
    p.add_argument("--max-panorama-width",type=int,default=8192,help="Warn above target width; not a device compatibility guarantee")
    p.add_argument("--paths-only",action="store_true",help="Skip optional Pillow image checks")
    p.add_argument("--version",action="version",version=VERSION)
    args=p.parse_args(argv)
    try:
        report=validate(read_config(args.config),args.root or args.config.parent,args.viewer_dir,check_images=not args.paths_only,max_panorama_width=args.max_panorama_width)
    except (OSError,ValueError,UnicodeError,RecursionError,RuntimeError) as e:
        print(f"Cannot inspect tour: {e}",file=sys.stderr);return 2
    if args.json:print(json.dumps(report,ensure_ascii=True,indent=2))
    else:
        print(f"PanoCheck {VERSION} | {report['scenes']} scenes, {report['static_links']} static links, {len(report['assets'])} local assets")
        for f in report["findings"]:
            print(f"{f['severity'].upper():7} {f['code']:25} {f['location']} — {f['detail']}")
        print(f"{report['errors']} errors, {report['warnings']} warnings")
    return 1 if report["errors"] or args.strict and report["warnings"] else 0
if __name__=="__main__":raise SystemExit(main())
