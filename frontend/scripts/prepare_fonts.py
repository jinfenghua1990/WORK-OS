"""Prepare four full PuHuiTi 3.0 font faces at build time, never at browser runtime.
Prefer the official archive; if the official server refuses access, use pinned
third-party TTF copies with exact Git blob verification and retain legal notice.
"""
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import hashlib
import json
import os
import shutil
import tempfile
import time
import zipfile

SOURCE = "https://puhuiti.oss-cn-hangzhou.aliyuncs.com/AlibabaPuHuiTi-3.zip"
MIRROR = "https://raw.githubusercontent.com/lCSSl/puhuiti/12c98b63ad3a2544cd92c6c3db37163090d5e2ba"
NOTICE = "https://raw.githubusercontent.com/flyanx/html-poster-to-psd/edd4e6fb00ce2a269d139fbc4051e7ec114cb330/fonts/LICENSE-AlibabaPuHuiTi-3.0.md"
NOTICE_BLOB = "01a1d89889e9de90aa8336bfefd6f6f7e859b421"
OUT = Path(__file__).resolve().parents[1] / "src" / "styles" / "generated-fonts"
WEIGHTS = {400: "55-Regular", 500: "65-Medium", 600: "75-SemiBold", 700: "85-Bold"}
BLOBS = {400: "a6eaf3613ee1160caf604ab3f11b303fdb5f8668",
         500: "38ee60f77e5c1f6db437e63c31b43a654fa4e231",
         600: "92532c4aa06dda0c3c1b2b6691cd9be6adc5cf87",
         700: "7edd4e5571806ba3698a5c104e76a5070dcd0019"}
FORMATS = {".woff2": ("woff2", b"wOF2"), ".otf": ("opentype", b"OTTO"), ".ttf": ("truetype", b"\x00\x01\x00\x00")}


def valid_font(path):
    return path.is_file() and path.stat().st_size > 100_000 and path.read_bytes()[:4] == FORMATS[path.suffix][1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_blob(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def download(url, path, retries=3):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 WORK-OS font build"})
    for attempt in range(retries + 1):
        try:
            with urlopen(req, timeout=120) as response, path.open("wb") as dst:
                shutil.copyfileobj(response, dst)
            return
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt >= retries:
                raise
            wait = 1.5 * (2**attempt)
            print(f"WORK-OS: transient HTTP {exc.code} downloading {path.name}, retrying in {wait:.1f}s...", flush=True)
            time.sleep(wait)
        except (URLError, TimeoutError) as exc:
            if attempt >= retries:
                raise
            wait = 1.5 * (2**attempt)
            print(f"WORK-OS: transient network error downloading {path.name} ({exc}), retrying in {wait:.1f}s...", flush=True)
            time.sleep(wait)


def verify_cache():
    try:
        manifest = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
        if manifest["source"] not in {SOURCE, MIRROR} or set(manifest["fonts"]) != {str(w) for w in WEIGHTS}:
            return False
        if os.environ.get("WORKOS_PUHUITI_ARCHIVE") or (os.environ.get("WORKOS_PUHUITI_OFFICIAL_ONLY") == "1" and manifest["source"] != SOURCE):
            return False
        for weight, data in manifest["fonts"].items():
            p = OUT / data["file"]
            if p.stem != "AlibabaPuHuiTi-3-" + WEIGHTS[int(weight)] or not valid_font(p) or sha(p) != data["sha256"]:
                return False
            if manifest["source"] == MIRROR and git_blob(p) != BLOBS[int(weight)]:
                return False
        return (OUT / "fonts.css").is_file() and (OUT / "legal-notice.md").is_file()
    except (OSError, ValueError, KeyError, TypeError):
        return False


def unpack(archive, prepared):
    with zipfile.ZipFile(archive) as z:
        members = {PurePosixPath(n.replace("\\", "/")).name.lower(): n for n in z.namelist() if not n.endswith("/")}
        for weight, suffix in WEIGHTS.items():
            stem = "AlibabaPuHuiTi-3-" + suffix
            for ext in FORMATS:
                name = stem + ext
                if name.lower() not in members:
                    continue
                p = prepared / name
                p.write_bytes(z.read(members[name.lower()]))
                if not valid_font(p):
                    raise ValueError("Invalid font file: " + name)
                break
            else:
                raise ValueError("Official archive missing required weight: " + suffix)
        for n in z.namelist():
            name = PurePosixPath(n.replace("\\", "/")).name
            if name and not n.endswith("/") and any(k in name.lower() for k in ("license", "readme", "法律声明", "授权", "使用说明")):
                (prepared / name).write_bytes(z.read(n))


def main():
    if verify_cache():
        print("WORK-OS: four PuHuiTi assets verified against cached manifest")
        return
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as td:
        temp = Path(td)
        archive = temp / "official.zip"
        prepared = temp / "prepared"
        prepared.mkdir()
        override = os.environ.get("WORKOS_PUHUITI_ARCHIVE")
        origin = SOURCE
        if override:
            shutil.copyfile(override, archive)
        else:
            try:
                print("WORK-OS: retrieving official PuHuiTi 3.0 archive", flush=True)
                download(SOURCE, archive)
            except (URLError, TimeoutError) as exc:
                if os.environ.get("WORKOS_PUHUITI_OFFICIAL_ONLY") == "1":
                    raise
                print(f"WORK-OS: official font download failed ({exc}); using pinned third-party copies, not an official-source verification", flush=True)
                origin = MIRROR
        if origin == SOURCE:
            unpack(archive, prepared)
        else:
            for weight, suffix in WEIGHTS.items():
                stem = "AlibabaPuHuiTi-3-" + suffix
                p = prepared / (stem + ".ttf")
                download(f"{MIRROR}/{stem}/{p.name}", p)
                if not valid_font(p) or git_blob(p) != BLOBS[weight]:
                    raise ValueError("Pinned mirror font verification failed: " + p.name)
        notice = prepared / "legal-notice.md"
        download(NOTICE, notice)
        if git_blob(notice) != NOTICE_BLOB:
            raise ValueError("Font legal notice verification failed")
        manifest = {"source": origin, "fonts": {}}
        css = []
        for weight, suffix in WEIGHTS.items():
            stem = "AlibabaPuHuiTi-3-" + suffix
            p = next((prepared / (stem + ext) for ext in FORMATS if (prepared / (stem + ext)).is_file()), None)
            if not p or not valid_font(p):
                raise ValueError("Missing verified font: " + stem)
            manifest["fonts"][str(weight)] = {"file": p.name, "sha256": sha(p)}
            css.append('@font-face { font-family: "WORK-OS PuHuiTi"; font-style: normal; font-weight: %d; font-display: swap; src: url("./%s") format("%s"); }' % (weight, p.name, FORMATS[p.suffix][0]))
        (prepared / "fonts.css").write_text("\n".join(css) + "\n", encoding="utf-8")
        (prepared / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        if OUT.exists():
            shutil.rmtree(OUT)
        prepared.rename(OUT)
    print("WORK-OS: all four font weights prepared; provenance:", origin)

if __name__ == "__main__":
    main()
