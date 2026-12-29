"""Find or install what uv cannot provide: the tesseract binary and its Japanese language data.

- tesseract: the one on PATH if it is version 5 or later, else mise installs the pinned version.
- language data: pinned files, checked by SHA-256, in $XDG_CACHE_HOME/document-translation/tessdata
  (default ~/.cache). They are always used, so OCR results do not depend on the machine's own data.
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

TESSERACT = "conda:tesseract@5.5.1"
MIN_MAJOR = 5
TESSDATA_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/e12c65a915945e4c28e237a9b52bc4a8f39a0cec"
TESSDATA_SHA256 = {
    "jpn.traineddata": "36bdf9ac823f5911e624c30d0553e890b8abc7c31a65b3ef14da943658c40b79",
    "jpn_vert.traineddata": "1258be6eb2a9851f18043234ad18cca13ed32690bfff62b335c898bbea371548",  # loaded by jpn
}


class DependencyError(Exception):
    pass


def usable(exe: str | Path) -> bool:
    try:
        r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    m = re.match(r"tesseract v?(\d+)\.", r.stdout + r.stderr)
    return r.returncode == 0 and m is not None and int(m[1]) >= MIN_MAJOR


def tesseract_dir() -> Path:
    found = shutil.which("tesseract")
    if found and usable(found):
        return Path(found).parent
    mise = shutil.which("mise")
    if not mise:
        raise DependencyError(f"no tesseract {MIN_MAJOR}+ on PATH, and mise is not on PATH to install it "
                              "(https://mise.jdx.dev)")

    def where() -> Path | None:
        # run outside the project, whose own mise.toml may be untrusted
        r = subprocess.run([mise, "where", TESSERACT], capture_output=True, text=True, cwd=Path.home())
        return Path(r.stdout.strip()) / "bin" if r.returncode == 0 else None

    bindir = where()
    if bindir is None:
        print(f"installing {TESSERACT} with mise", file=sys.stderr)
        r = subprocess.run([mise, "install", TESSERACT], stdout=sys.stderr, cwd=Path.home())
        bindir = where()
        if r.returncode != 0 or bindir is None:
            raise DependencyError(f"`mise install {TESSERACT}` failed (exit {r.returncode})")
    if not usable(bindir / "tesseract"):
        raise DependencyError(f"{bindir / 'tesseract'} does not run; try `mise install --force {TESSERACT}`")
    return bindir


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def tessdata_dir() -> Path:
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    out = cache / "document-translation" / "tessdata"
    out.mkdir(parents=True, exist_ok=True)
    for name, want in TESSDATA_SHA256.items():
        if (out / name).exists() and sha256(out / name) == want:
            continue
        print(f"downloading {name}", file=sys.stderr)
        # a private temp file and an atomic rename keep parallel runs from seeing a partial file
        fd, tmp = tempfile.mkstemp(dir=out, prefix=f".{name}.")
        try:
            with os.fdopen(fd, "wb") as f, urllib.request.urlopen(f"{TESSDATA_URL}/{name}", timeout=60) as r:
                shutil.copyfileobj(r, f)
            got = sha256(Path(tmp))
            if got != want:
                raise DependencyError(f"{name}: SHA-256 is {got}, expected {want}")
            os.replace(tmp, out / name)
        except OSError as e:
            raise DependencyError(f"cannot download {name}: {e}") from e
        finally:
            Path(tmp).unlink(missing_ok=True)
    return out


def ocr_env() -> dict[str, str]:
    return {"PATH": f"{tesseract_dir()}{os.pathsep}{os.environ.get('PATH', '')}",
            "TESSDATA_PREFIX": str(tessdata_dir())}
