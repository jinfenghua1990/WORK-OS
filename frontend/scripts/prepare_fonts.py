"""Prepare unmodified original Alibaba PuHuiTi 3.0 assets before Vite starts.
No browser CDN requests; fail builds instead of silently using substitute fonts.
"""
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen
import hashlib
import json
import os
import shutil
import tempfile
import zipfile

SOURCE = "https://puhuiti.oss-cn-hangzhou.aliyuncs.com/AlibabaPuHuiTi-3.zip"
OUT = Path(__file__).resolve().parents[1] / "src" / "styles" / "generated-fonts"
WEIGHTS = {400: "55-Regular", 500: "65-Medium", 600: "75-SemiBold", 700: "85-Bold"}
FORMATS = {".woff2": ("woff2", b"wOF2"), ".otf": ("opentype", b"OTTO"), ".ttf": ("truetype", b"\x00\x01\x00\x00")}

def valid_font(path):
    return path.is_file() and path.stat().st_size > 100_000 and path.read_bytes()[:4] == FORMATS[path.suffix][1]

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def verify_cache():
    try:
        manifest = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
        if manifest["source"] != SOURCE or set(manifest["fonts"]) != {str(w) for w in WEIGHTS}:
            return False
        for weight, data in manifest["fonts"].items():
            p = OUT / data["file"]
            if p.stem != "AlibabaPuHuiTi-3-" + WEIGHTS[int(weight)] or not valid_font(p) or sha(p) != data["sha256"]:
                return False
        return (OUT / "fonts.css").is_file()
    except (OSError, ValueError, KeyError, TypeError):
        return False

def main():
    if verify_cache():
        print("WORK-OS: four original PuHuiTi font assets verified")
        return
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as td:
        temp = Path(td)
        archive = temp / "official.zip"
        override = os.environ.get("WORKOS_PUHUITI_ARCHIVE")
        if override:
            shutil.copyfile(override, archive)
        else:
            print("WORK-OS: retrieving official PuHuiTi 3.0 archive at build time", flush=True)
            with urlopen(Request(SOURCE, headers={"User-Agent": "WORK-OS font build"}), timeout=120) as response, archive.open("wb") as dst:
                shutil.copyfileobj(response, dst)
        prepared = temp / "prepared"
        prepared.mkdir()
        manifest = {"source": SOURCE, "archive_sha256": sha(archive), "fonts": {}}
        css = []
        with zipfile.ZipFile(archive) as z:
            members = {PurePosixPath(n.replace("\\", "/")).name.lower(): n for n in z.namelist() if not n.endswith("/")}
            for weight, suffix in WEIGHTS.items():
                stem = "AlibabaPuHuiTi-3-" + suffix
                for ext, (fmt, _) in FORMATS.items():
                    name = stem + ext
                    if name.lower() not in members:
                        continue
                    p = prepared / name
                    p.write_bytes(z.read(members[name.lower()]))
                    if not valid_font(p):
                        raise ValueError("Invalid official font file: " + name)
                    manifest["fonts"][str(weight)] = {"file": name, "sha256": sha(p)}
                    css.append('@font-face { font-family: "WORK-OS PuHuiTi"; font-style: normal; font-weight: %d; font-display: swap; src: url("./%s") format("%s"); }' % (weight, name, fmt))
                    break
                else:
                    raise ValueError("Official archive missing required weight: " + suffix)
            # Retain any supplied legal statements/manuals unchanged in the build preparation directory.
            for n in z.namelist():
                name = PurePosixPath(n.replace("\\", "/")).name
                if name and not n.endswith("/") and any(k in name.lower() for k in ("license", "readme", "法律声明", "授权", "使用说明")):
                    (prepared / name).write_bytes(z.read(n))
        (prepared / "fonts.css").write_text("\n".join(css) + "\n", encoding="utf-8")
        (prepared / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        if OUT.exists():
            shutil.rmtree(OUT)
        prepared.rename(OUT)
    print("WORK-OS: all four original weights prepared; Vite will bundle same-origin assets")

if __name__ == "__main__":
    main()
