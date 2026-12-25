#!/usr/bin/env python3
"""Offline preflight for static website release ZIPs or directories."""
from __future__ import annotations
import argparse, json, posixpath, re, sys, zipfile, unicodedata, zlib
from pathlib import Path, PurePosixPath
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin, unquote, quote

VERSION = "0.4.0"
MAX_FILE = 8 * 1024 * 1024
MAX_FILES = 20000
MAX_FINDINGS = 10000
MAX_SCAN_BYTES = 128 * 1024 * 1024
SENSITIVE = {".env", ".git", ".npmrc", "id_rsa", "id_ed25519", ".DS_Store"}
def srcset_urls(value):
    """Extract image candidate URLs, preserving commas inside data/ordinary URLs.
    Descriptors are skipped; this is a conservative link scan, not a browser validator.
    """
    whitespace=" \t\n\r\f"
    i,n=0,len(value)
    while i<n:
        while i<n and (value[i] in whitespace or value[i]==","):i+=1
        start=i
        while i<n and value[i] not in whitespace:i+=1
        url=value[start:i]
        if not url:break
        if url.endswith(","):
            candidate=url.rstrip(",")
            if candidate:yield candidate
            continue
        yield url
        depth=0
        while i<n:
            ch=value[i];i+=1
            if ch=="(":depth+=1
            elif ch==")" and depth:depth-=1
            elif ch=="," and depth==0:break
class Page(HTMLParser):
    def __init__(self, content: str):
        super().__init__(convert_charrefs=True)
        self.refs=[]; self.ids=set(); self.missing_alt=[]; self.title=[]; self.in_title=False
        self.lang=False; self.viewport=False; self.base_href=None; self.style_sources=[]; self.in_style=False; self.feed(content); self.close()
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=="html": self.lang=bool(a.get("lang"))
        if tag=="title": self.in_title=True
        if tag=="base" and a.get("href") is not None and self.base_href is None: self.base_href=a["href"]
        if tag=="style": self.in_style=True
        if a.get("style"): self.style_sources.append((a["style"],self.getpos()[0]))
        if tag=="meta" and (a.get("name") or "").lower()=="viewport": self.viewport=True
        if a.get("id"): self.ids.add(a["id"])
        if tag=="a" and a.get("name"): self.ids.add(a["name"])
        if tag=="img" and "alt" not in a: self.missing_alt.append(self.getpos()[0])
        srcset=a.get("srcset") if tag in ("img","source") else a.get("imagesrcset") if tag=="link" else None
        if srcset:
            for url in srcset_urls(srcset): self.refs.append((url,self.getpos()[0]))
        for attr in ({"a":("href",),"link":("href",),"script":("src",),"img":("src",),"video":("src","poster"),"audio":("src",),"source":("src",),"iframe":("src",)}.get(tag,())):
            if a.get(attr): self.refs.append((a[attr],self.getpos()[0]))
    def handle_startendtag(self, tag, attrs): self.handle_starttag(tag, attrs)
    def handle_endtag(self, tag):
        if tag=="title": self.in_title=False
        if tag=="style": self.in_style=False
    def handle_data(self, text):
        if self.in_title: self.title.append(text)
        if self.in_style: self.style_sources.append((text,self.getpos()[0]))
def safe_name(name):
    return bool(name and all(part not in ("", ".", "..") for part in name.split("/")) and "\\" not in name and not re.match(r"^[A-Za-z]:",name) and not any(ord(c)<32 or ord(c)==127 for c in name))
def inspect(source: Path, mount_prefix="/"):
    if not isinstance(mount_prefix,str) or not mount_prefix.startswith("/") or not mount_prefix.endswith("/") or "//" in mount_prefix or any(x in mount_prefix for x in ("?","#","\\")) or ".." in PurePosixPath(mount_prefix).parts:
        raise ValueError("Mount prefix must be a root-relative directory such as /project/.")
    findings=[]; contents={}; files=set(); scanned_bytes=0; tree={}; lower={}
    def collision_key(name):return unicodedata.normalize("NFC",name).casefold()
    def add(severity, code, path, message, line=None):
        if len(findings)>=MAX_FINDINGS:raise ValueError("Finding count exceeds report limit.")
        findings.append(dict(severity=severity,code=code,path=path,message=message,**({"line":line} if line is not None else {})))
    def register_tree(name, kind):
        parts=name.split("/")
        for n in range(1,len(parts)+1):
            part="/".join(parts[:n]); mode=kind if n==len(parts) else "directory"; key=collision_key(part)
            if key in tree:
                old, oldmode=tree[key]
                if old!=part:add("error","case-collision",part,"Path collides on case-insensitive or Unicode-normalizing filesystems: "+old)
                if oldmode!=mode:add("error","file-directory-collision",part,"Path used as both file and directory: "+old)
            else:tree[key]=(part,mode)
    def register(name, size, load):
        nonlocal scanned_bytes
        if not safe_name(name):
            add("error","unsafe-path",name,"Path is unsafe in a distributed archive.");return
        if name in files:
            add("error","duplicate-path",name,"Duplicate file path.");return
        files.add(name); register_tree(name,"file"); lower[collision_key(name)]=name
        if any(part.casefold() in {x.casefold() for x in SENSITIVE} or part.casefold().startswith(".env.") or part.casefold().endswith((".pem",".key")) for part in PurePosixPath(name).parts):
            add("warning","sensitive-name",name,"Potentially sensitive or unnecessary file; review before release.")
        if name.lower().endswith((".html",".htm",".css")):
            if size>MAX_FILE: add("warning","scan-limit",name,"Source file exceeds scan limit.");return
            if scanned_bytes + size > MAX_SCAN_BYTES: add("warning","scan-limit",name,"Aggregate source scan limit reached.");return
            scanned_bytes += size
            try: contents[name]=load().decode("utf-8-sig")
            except (UnicodeError,OSError,RuntimeError,NotImplementedError,EOFError,zlib.error,zipfile.BadZipFile):add("error","unreadable-source",name,"Could not read UTF-8 source.")
    if source.is_dir():
        paths=[]
        for p in source.rglob("*"):
            paths.append(p)
            if len(paths)>MAX_FILES:raise ValueError("Directory entry count exceeds scan limit.")
        for p in sorted(paths):
            name=p.relative_to(source).as_posix()
            if p.is_symlink(): add("warning","symlink",name,"Symbolic link skipped.");continue
            if p.is_dir():
                if not safe_name(name):add("error","unsafe-path",name,"Unsafe directory name.")
                else:register_tree(name,"directory")
                continue
            if not p.is_file():continue
            register(name,p.stat().st_size,lambda p=p:p.read_bytes())
    else:
        with zipfile.ZipFile(source) as z:
            infos=z.infolist()
            if len(infos)>MAX_FILES: raise ValueError("Archive entry count exceeds scan limit.")
            for info in infos:
                mode=info.external_attr>>16
                if mode & 0o170000 == 0o120000:
                    add("error","symlink",info.filename,"Archive symbolic link skipped.");continue
                if info.is_dir():
                    name=info.filename[:-1]
                    if not safe_name(name):add("error","unsafe-path",info.filename,"Unsafe archive directory.")
                    else:register_tree(name,"directory")
                    continue
                register(info.filename,info.file_size,lambda info=info:z.read(info))
    pages={k:Page(v) for k,v in contents.items() if k.lower().endswith((".html",".htm"))}
    if not pages: add("error","no-html",".","No readable HTML files found.")
    if "index.html" not in files: add("warning","missing-index",".","No index.html at release root; confirm deployment layout.")
    if not any(PurePosixPath(f).name.lower().startswith(("readme","license","licence")) for f in files):
        add("warning","missing-docs",".","No README or license file found.")
    def check_ref(page, ref, line=None):
        if not ref.strip() or ref.startswith("//"):return
        try: u=urlsplit(ref)
        except ValueError:add("warning","invalid-url",page,"Could not parse URL: "+ref,line);return
        if u.scheme:return
        if page in pages and pages[page].base_href is not None:
            try:
                origin="https://releasecheck.invalid"
                document=origin+mount_prefix+quote(page,safe="/")
                base=urljoin(document,pages[page].base_href)
                if urlsplit(base).netloc!="releasecheck.invalid" or urlsplit(base).scheme!="https":return
                u=urlsplit(urljoin(base,ref))
                if u.netloc!="releasecheck.invalid" or u.scheme!="https":return
            except ValueError:add("warning","invalid-url",page,"Could not resolve base URL: "+ref,line);return
        path=unquote(u.path)
        if path.startswith("/"):
            normalized=posixpath.normpath(path)
            if mount_prefix!="/" and not (normalized+"/").startswith(mount_prefix):
                add("error","outside-mount",page,"Root-relative target is outside deployment prefix: "+ref,line);return
            target=normalized[len(mount_prefix):] if mount_prefix!="/" else normalized.lstrip("/")
        elif not path:target=page
        else:target=posixpath.normpath(posixpath.join(posixpath.dirname(page),path))
        if target==".." or target.startswith("../"):
            add("error","outside-root",page,"Reference escapes release root: "+ref,line);return
        if target in (".",""):target="index.html"
        elif path.endswith("/") or target not in files and target+"/index.html" in files:target=target.rstrip("/")+"/index.html"
        if target not in files:
            code="case-mismatch" if collision_key(target) in lower else "broken-reference"
            add("error",code,page,"Missing local target: "+ref,line);return
        if u.fragment and target in pages and unquote(u.fragment) not in pages[target].ids:
            add("warning","missing-anchor",page,"No matching anchor: "+ref,line)
    for name,page in sorted(pages.items()):
        if page.base_href is not None:add("warning","base-href",name,"HTML base href present: simple local references checked, external base references skipped; confirm in browser.")
        if not "".join(page.title).strip():add("warning","missing-title",name,"Page title is missing.")
        if not page.lang:add("warning","missing-lang",name,"HTML language attribute is missing.")
        if not page.viewport:add("warning","missing-viewport",name,"Viewport meta tag is missing.")
        for line in page.missing_alt:add("warning","missing-alt",name,"Image has no alt attribute (decorative images may use alt=\"\").",line)
        for ref,line in page.refs:check_ref(name,ref,line)
    def css_refs(name,content,line=None):
        content=re.sub(r"/\*.*?\*/","",content,flags=re.S)
        for m in re.finditer(r"url\(\s*(['\"]?)(.*?)\1\s*\)",content,flags=re.I):
            check_ref(name,m.group(2).strip(),line)
        for m in re.finditer(r"@import\s+(['\"])(.+?)\1",content,flags=re.I):
            check_ref(name,m.group(2).strip(),line)
    for name,page in sorted(pages.items()):
        for content,line in page.style_sources:css_refs(name,content,line)
    for name,content in sorted(contents.items()):
        if name.lower().endswith(".css"):css_refs(name,content)
    findings.sort(key=lambda x:(x["severity"]!="error",x["path"],x.get("line",0),x["code"]))
    return {"version":VERSION,"files":len(files),"html_pages":len(pages),"errors":sum(x["severity"]=="error" for x in findings),"warnings":sum(x["severity"]=="warning" for x in findings),"findings":findings}
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path,help="Static release directory or ZIP")
    p.add_argument("--json",action="store_true",help="Emit a JSON report")
    p.add_argument("--mount-prefix",default="/",help="Deployment URL directory, e.g. /repo/ on GitHub Pages")
    p.add_argument("--strict",action="store_true",help="Also fail on warnings")
    p.add_argument("--version",action="version",version=VERSION)
    args=p.parse_args(argv)
    try: report=inspect(args.source,args.mount_prefix)
    except (OSError,ValueError,zipfile.BadZipFile) as e:
        print(f"Cannot inspect release: {e}",file=sys.stderr);return 2
    if args.json:print(json.dumps(report,ensure_ascii=False,indent=2))
    else:
        print(f"ReleaseCheck {VERSION} | {report['files']} files, {report['html_pages']} pages")
        for f in report["findings"]:
            print(f"{f['severity'].upper():7} {f['code']:18} {f['path']}"+(f":{f['line']}" if "line" in f else "")+f" — {f['message']}")
        print(f"{report['errors']} errors, {report['warnings']} warnings")
    return 1 if report["errors"] or args.strict and report["warnings"] else 0
if __name__=="__main__":raise SystemExit(main())
