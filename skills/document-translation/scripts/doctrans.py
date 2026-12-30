#!/usr/bin/env -S uv run --locked --script
# /// script
# requires-python = ">=3.14,<3.15"
# dependencies = [
#   "numpy==2.5.5",
#   "opencv-python-headless==5.1.0.95",
#   "pillow==13.0.0",
#   "pymupdf==2.3",
#   "pymupdf-fonts==1.0.5",
# ]
# ///
"""Entry point of the document-translation pipeline.

  doctrans.py [-C PROJECT] COMMAND [ARGS...]        (COMMAND --help shows a command's own options)

Commands, in pipeline order:
  extract IN.pdf     pages -> src/p-NNN.png at native resolution; tells scans from born-digital pages
  preprocess [N..]   deskew and clean the scans -> clean/sNN.png
  ocr [N..]          tesseract drafts and the PDF's own text -> specs/draft/sNN.json
  view, snap         inspect pages and tighten boxes while writing specs/sNN.json
  toc_build          printed contents pages -> their specs and specs/toc.json
  review             blind second read of the scan: prepare, compare, resolve
  render             previews (--pages N), or the full build, QA gate and publication
  verify             QA gate on the published pair
  models             warn if omp's blind-reader agent is pinned to an outdated model
  deps               install everything now instead of on first use
  test               run the pipeline tests

PROJECT is the working directory of one document (default: current directory).
uv provides Python and the packages; deps.py provides tesseract and its language data when needed.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # keep __pycache__ out of the skill directory, which may be auto-committed
import deps  # noqa: E402
import models  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
STAGES = ("extract", "preprocess", "ocr", "view", "snap", "toc_build", "review", "render", "verify", "models")


def needs_ocr(command: str, args: list[str]) -> bool:
    if {"-h", "--help"} & set(args):
        return False
    preview = any(a.split("=")[0] == "--pages" for a in args)
    return command in ("ocr", "verify", "deps", "test") or (command == "render" and not preview)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-C", "--project", type=Path, default=Path("."), help="project directory (default: .)")
    ap.add_argument("command", choices=[*STAGES, "deps", "test"])
    ap.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args()

    if not a.project.is_dir():
        ap.error(f"project directory does not exist: {a.project}")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if needs_ocr(a.command, a.args):
        try:
            env.update(deps.ocr_env())
        except deps.DependencyError as e:
            print(f"DEPENDENCY ERROR: {e}", file=sys.stderr)
            return 3
    if a.command == "deps":
        print("tesseract:", env["PATH"].split(os.pathsep)[0])
        print("language data:", env["TESSDATA_PREFIX"])
        return 0
    script = SCRIPTS.parent / "tests/run_tests.py" if a.command == "test" else SCRIPTS / f"{a.command}.py"
    code = subprocess.run([sys.executable, str(script), *a.args], cwd=a.project, env=env).returncode
    if code == 0 and a.command == "review" and a.args[:1] == ["prepare"] and not {"-h", "--help"} & set(a.args):
        models.check()  # advice only: the packets are ready either way
    return code


if __name__ == "__main__":
    sys.exit(main())
