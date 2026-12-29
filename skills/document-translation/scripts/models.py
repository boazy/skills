"""Warn when omp's blind-reader agent is pinned to an outdated vision model.

  models.py        exit 0: up to date, or nothing to check here; 1: warnings; 2: the check itself failed

Compares each model in the agent file with the models omp can use now (`omp models refresh`). It warns when
the same line has a newer version, when another line of the provider has a higher version number, and when
omp no longer lists the model. It changes nothing: a newer model should be tried before it is pinned.
doctrans.py also runs it after `review prepare`.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# claude-opus-5-6, gpt-6.3-astra; a trailing date or a "-preview" style suffix is not part of the version
VERSIONED = re.compile(r"(?P<head>.*?)-(?P<major>\d{1,2})(?:[.-](?P<minor>\d{1,2}))?(?P<tail>-[a-z][a-z-]*)?(?:-\d{6,8})?")


class CheckError(Exception):
    pass


def parse(model_id):
    """(line, (major, minor)) such as ("gpt-astra", (6, 3)), or None if the name has no such version."""
    m = VERSIONED.fullmatch(model_id)
    return (m["head"] + (m["tail"] or ""), (int(m["major"]), int(m["minor"] or 0))) if m else None


def agent_file():
    home = Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp" / "agent")
    return home / "agents" / "blind-reader.md"


def pinned(text):
    """Entries of the frontmatter's `model` key, without the reasoning effort."""
    front = re.match(r"---\n(.*?\n)---", text, re.S)
    m = front and re.search(r"^model:[ \t]*(\S.*)?\n((?:[ \t]+-.*\n)*)", front[1], re.M)
    values = ([m[1]] if m[1] else []) + re.findall(r"^[ \t]+-[ \t]*(.+)$", m[2], re.M) if m else []
    if not values:
        raise CheckError("the blind-reader agent file sets no model")
    return [re.sub(r":(minimal|low|medium|high|xhigh|max)$", "", v.strip().strip("\"'")) for v in values]


def warnings(pins, catalog):
    """catalog: omp's model entries (provider, id, input)."""
    out = []
    for pin in pins:
        provider, _, model_id = pin.partition("/")
        vision = [m["id"] for m in catalog if m["provider"] == provider and "image" in m["input"]]
        current = parse(model_id)
        if not model_id or not current:
            out.append(f"{pin}: not an exact provider/model version, so its age cannot be checked")
            continue
        if model_id not in vision:
            out.append(f"{pin}: not among the vision models omp can use now")
        newer = {}
        for other in vision:
            parsed = parse(other)
            if parsed and parsed[1] > max(current[1], newer.get(parsed[0], (None, (0, 0)))[1]):
                newer[parsed[0]] = (other, parsed[1])
        same = newer.pop(current[0], None)
        if same:
            out.append(f"{pin}: a newer version is available: {provider}/{same[0]}")
        if newer:
            names = ", ".join(sorted(f"{provider}/{name}" for name, _ in newer.values()))
            out.append(f"{pin}: other model lines have a higher version, check whether one is stronger: {names}")
    return out


def load_catalog(omp):
    try:
        r = subprocess.run([omp, "models", "refresh", "--json"], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise CheckError(f"`omp models refresh` failed: {r.stderr.strip()[-300:]}")
        return [{k: m[k] for k in ("provider", "id", "input")} for m in json.loads(r.stdout)["models"]]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as e:
        raise CheckError(f"cannot read omp's model list: {type(e).__name__}: {e}") from e


def check():
    """Print warnings to stderr and return the exit code."""
    omp, agent = shutil.which("omp"), agent_file()
    if not omp or not agent.exists():
        return 0
    try:
        try:
            text = agent.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise CheckError(f"cannot read {agent}: {e}") from e
        found = warnings(pinned(text), load_catalog(omp))
    except CheckError as e:
        print(f"MODEL CHECK SKIPPED: {e}", file=sys.stderr)
        return 2
    for w in found:
        print(f"MODEL WARNING: {w}", file=sys.stderr)
    if found:
        print(f"MODEL WARNING: the blind reader's models are set in {agent.resolve()}. Tell the user.", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    code = check()
    if code == 0:
        print("no newer blind-reader model found")
    sys.exit(code)
