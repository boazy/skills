#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = [
#   "ruamel.yaml>=0.19.0,<0.20.0",
# ]
# ///

"""Measure whether skill descriptions make an agent load the right skill.

Each skill in skills/ has an eval set in evals/triggers/<skill>.json: a list of
{"query", "should_trigger", "split"} objects, where split is "train" or
"validation". A run sends every query to a real agent (omp or Claude Code) whose
skill catalogue holds all installed skills (--installed, default ~/.agents/skills),
with this repository's skills replacing installed ones of the same name. A run
counts as triggered when the agent loads the skill under test.

Usage
-----
    evals/triggers.py check
    evals/triggers.py run slack deep-wiki --limit 4 --runs 1
    evals/triggers.py run --all --split train --json /tmp/train.json
    evals/triggers.py run slack --description @/tmp/candidate.txt
    evals/triggers.py run slack --agent claude --model haiku

`check` validates every eval set and every description without calling a model.

`run` options:
    --split train|validation|all   which queries to send (default all)
    --runs N                       runs per query (default 3)
    --threshold T                  a query counts as triggering when at least
                                   this fraction of its runs triggered (default 0.5)
    --jobs N                       agent processes in parallel (default 4)
    --timeout S                    seconds per run (default 120)
    --max-turns N                  end a run as not triggered after N completed
                                   model turns (default 3)
    --agent omp|claude             agent under test (default omp)
    --model M                      model; default is the agent's configured model
    --description TEXT|@FILE       candidate description for the one named skill;
                                   applied to a temporary copy, SKILL.md is untouched
    --installed DIR                installed skills (default ~/.agents/skills)
    --limit N                      first N queries, alternating should-trigger and
                                   should-not-trigger, for smoke runs
    --json FILE                    write every run's outcome to FILE

A run ends as soon as the skill under test loads. Loading another skill first does
not end it. It ends as not triggered when the agent finishes or after --max-turns
turns. Timeouts, non-zero exits, provider errors and unparseable output are errors:
the run is retried once, and a query with a remaining error is reported as ERROR,
never as a pass.

Exit status: 0 every query passed, 1 some query failed, 2 an agent run errored
(or the input was invalid), 130 interrupted.

Isolation: the agent gets only its read tool (plus Claude Code's Skill tool), no
MCP servers, extensions, hooks, plugins, context files or rules, and an empty
temporary working directory. Each run is checked against that, and a run that
breaks it is stopped and reported as an error.

Optimizing a description
------------------------
Follows https://agentskills.io/skill-creation/optimizing-descriptions.

1. Evaluate the current description on both splits:
       evals/triggers.py run SKILL --json base.json
2. Read only the train failures: misses (should trigger, did not) and false
   triggers (should not, did), with the skills that loaded instead.
3. Write a candidate that generalizes from those failures: broaden the scope for
   misses, state the boundary with the competing skill for false triggers. Do not
   copy words from failed queries. Keep it under 1024 characters.
4. Evaluate the candidate without touching SKILL.md:
       evals/triggers.py run SKILL --description @cand1.txt --json cand1.json
5. Repeat 2-4, about five times, using train results only.
6. Pick the candidate with the best validation pass count, not necessarily the
   last one, and put it in SKILL.md. Run `evals/triggers.py check`.

Never edit a description because of a validation failure; that turns the
validation split into a second train split.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from ruamel.yaml import YAML

EVALS_DIR = Path(__file__).resolve().parent
SETS_DIR = EVALS_DIR / "triggers"
SKILLS_DIR = EVALS_DIR.parent / "skills"
DEFAULT_INSTALLED = Path.home() / ".agents" / "skills"

EXIT_OK, EXIT_FAILED, EXIT_ERROR, EXIT_INTERRUPTED = 0, 1, 2, 130
DESCRIPTION_LIMIT = 1024
SPLITS = ("train", "validation")
MIN_PER_CLASS = 8
VALIDATION_SHARE = (0.3, 0.5)
CLASS_SHARE_TOLERANCE = 0.15
KILL_GRACE_SECONDS = 3


class SkillName(str):
    """A skill's name as agents see it: 1-64 lowercase letters, digits and single hyphens."""

    __slots__ = ()
    _PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

    def __new__(cls, value: str) -> SkillName:
        if len(value) > 64 or not cls._PATTERN.fullmatch(value):
            raise ValueError(f"invalid skill name {value!r}")
        return super().__new__(cls, value)


# ── Frontmatter ──────────────────────────────────────────────────────────────


def _yaml() -> YAML:
    y = YAML()  # round-trip, so a rewritten frontmatter keeps its other fields
    y.width = 4096
    return y


def split_frontmatter(text: str) -> tuple[str, str]:
    """Return (frontmatter, rest) where rest starts at the closing `---` line."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError("no frontmatter")
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "".join(lines[1:i]), "".join(lines[i:])
    raise ValueError("unterminated frontmatter")


def parse_frontmatter(text: str) -> dict:
    data = _yaml().load(split_frontmatter(text)[0])
    if not isinstance(data, dict):
        raise ValueError("frontmatter is not a mapping")
    return data


def with_description(text: str, description: str) -> str:
    front, rest = split_frontmatter(text)
    y = _yaml()
    data = y.load(front)
    data["description"] = description
    out = io.StringIO()
    y.dump(data, out)
    return f"---\n{out.getvalue()}{rest}"


def description_problems(description: object) -> list[str]:
    if not isinstance(description, str) or not description.strip():
        return ["description is missing or empty"]
    if len(description) > DESCRIPTION_LIMIT:
        return [f"description is {len(description)} characters, over the {DESCRIPTION_LIMIT} limit"]
    return []


# ── Skills and catalogue ─────────────────────────────────────────────────────


@dataclass(frozen=True)
class Skill:
    name: SkillName
    dir: Path
    source: str  # "repo" or "installed"

    @property
    def skill_md(self) -> Path:
        return self.dir / "SKILL.md"


def discover(root: Path, source: str, warn: bool) -> dict[SkillName, Skill]:
    skills: dict[SkillName, Skill] = {}
    if not root.is_dir():
        return skills
    for entry in sorted(root.iterdir()):
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            front = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
            name = SkillName(str(front.get("name") or entry.name))
        except Exception as e:  # an unreadable installed skill is not ours to fix
            if warn:
                print(f"warning: skipping {skill_md}: {e}", file=sys.stderr)
            continue
        skills[name] = Skill(name, entry, source)
    return skills


def repo_skill_dirs() -> list[Path]:
    return sorted(p for p in SKILLS_DIR.iterdir() if (p / "SKILL.md").is_file())


def build_catalogue(installed: Path) -> dict[SkillName, Skill]:
    catalogue = discover(installed, "installed", warn=True)
    catalogue.update(discover(SKILLS_DIR, "repo", warn=True))
    return dict(sorted(catalogue.items()))


def materialize(
    catalogue: dict[SkillName, Skill], dest: Path, candidate: tuple[SkillName, str] | None
) -> Path:
    """Write the catalogue to dest/.claude/skills/<name>/ and return that skills directory.

    SKILL.md is copied (with the candidate description applied); the skill's other
    top-level files are symlinked so a loaded skill can still reach its references.
    """
    skills_root = dest / ".claude" / "skills"
    for name, skill in catalogue.items():
        target = skills_root / name
        target.mkdir(parents=True)
        text = skill.skill_md.read_text(encoding="utf-8")
        if candidate and candidate[0] == name:
            text = with_description(text, candidate[1])
        (target / "SKILL.md").write_text(text, encoding="utf-8")
        for child in skill.dir.iterdir():
            if child.name != "SKILL.md":
                (target / child.name).symlink_to(child.resolve())
    return skills_root


# ── Eval sets ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class EvalQuery:
    query: str
    should_trigger: bool
    split: str


def load_set(skill: str) -> list[EvalQuery]:
    data = json.loads((SETS_DIR / f"{skill}.json").read_text(encoding="utf-8"))
    return [EvalQuery(**item) for item in data]


def _normalize(query: str) -> str:
    return " ".join(query.casefold().split())


def set_problems(path: Path) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for one eval set file."""
    errors: list[str] = []
    warnings: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return [f"cannot read: {e}"], []
    if not isinstance(data, list) or not data:
        return ["must be a non-empty JSON list"], []
    seen: dict[str, int] = {}
    counts: Counter[tuple[str, bool]] = Counter()
    for i, item in enumerate(data):
        where = f"item {i}"
        if not isinstance(item, dict) or set(item) != {"query", "should_trigger", "split"}:
            errors.append(f"{where}: needs exactly the keys query, should_trigger, split")
            continue
        query, label, split = item["query"], item["should_trigger"], item["split"]
        if not isinstance(query, str) or not query.strip():
            errors.append(f"{where}: query must be a non-empty string")
            continue
        if query != query.strip() or query[0] in "-@":
            errors.append(f"{where}: query must not have surrounding whitespace or start with - or @")
        if not isinstance(label, bool):
            errors.append(f"{where}: should_trigger must be true or false")
        if split not in SPLITS:
            errors.append(f"{where}: split must be one of {', '.join(SPLITS)}")
        key = _normalize(query)
        if key in seen:
            errors.append(f"{where}: duplicates item {seen[key]}")
        seen[key] = i
        if isinstance(label, bool) and split in SPLITS:
            counts[split, label] += 1
    if errors:
        return errors, warnings
    total = sum(counts.values())
    for label, word in ((True, "should-trigger"), (False, "should-not-trigger")):
        n = counts["train", label] + counts["validation", label]
        if n < MIN_PER_CLASS:
            warnings.append(f"only {n} {word} queries; aim for 8-10")
        for split in SPLITS:
            if counts[split, label] == 0:
                errors.append(f"{split} split has no {word} queries")
    share = (counts["validation", True] + counts["validation", False]) / total
    low, high = VALIDATION_SHARE
    if not low <= share <= high:
        errors.append(f"validation holds {share:.0%} of queries; keep it between {low:.0%} and {high:.0%}")
    for label, word in ((True, "should-trigger"), (False, "should-not-trigger")):
        n = counts["train", label] + counts["validation", label]
        if n and abs(counts["validation", label] / n - share) > CLASS_SHARE_TOLERANCE:
            errors.append(
                f"{word} queries are {counts['validation', label]}/{n} in validation, "
                f"out of proportion with the set's {share:.0%}"
            )
    return errors, warnings


def cmd_check(_: argparse.Namespace) -> int:
    errors: list[str] = []
    warnings: list[str] = []
    names: set[str] = set()
    for skill_dir in repo_skill_dirs():
        rel = skill_dir.relative_to(SKILLS_DIR.parent)
        try:
            front = parse_frontmatter((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        except Exception as e:
            errors.append(f"{rel}/SKILL.md: {e}")
            continue
        if front.get("name") != skill_dir.name:
            errors.append(f"{rel}/SKILL.md: name {front.get('name')!r} must match the directory name")
        errors += [f"{rel}/SKILL.md: {p}" for p in description_problems(front.get("description"))]
        names.add(skill_dir.name)
        if not (SETS_DIR / f"{skill_dir.name}.json").is_file():
            errors.append(f"{rel}: no eval set {SETS_DIR.relative_to(SKILLS_DIR.parent)}/{skill_dir.name}.json")
    for path in sorted(SETS_DIR.glob("*.json")):
        rel = path.relative_to(SKILLS_DIR.parent)
        if path.stem not in names:
            errors.append(f"{rel}: no skill named {path.stem} in skills/")
            continue
        errs, warns = set_problems(path)
        errors += [f"{rel}: {e}" for e in errs]
        warnings += [f"{rel}: {w}" for w in warns]
    for w in warnings:
        print(f"warning: {w}")
    for e in errors:
        print(f"error: {e}")
    print(f"checked {len(names)} skills: {'FAILED' if errors else 'ok'}")
    return EXIT_FAILED if errors else EXIT_OK


# ── Agent adapters ───────────────────────────────────────────────────────────


class Outcome(StrEnum):
    TRIGGERED = "triggered"
    NOT_TRIGGERED = "not_triggered"
    ERROR = "error"


@dataclass
class RunState:
    loaded: list[str] = field(default_factory=list)
    turns: int = 0
    finished: bool = False
    error: str | None = None
    violation: str | None = None
    model: str | None = None
    responses: set[str] = field(default_factory=set)  # model response ids seen so far
    unavailable: dict[str, object] = field(default_factory=dict)  # call id -> tool the agent lacks

    def call_unavailable(self, call_id: object, tool: object) -> None:
        # Models sometimes call tools they were not given; the agent must reject the call.
        if isinstance(call_id, str):
            self.unavailable[call_id] = tool
        else:
            self.violation = f"agent called tool {tool!r}"

    def result_of(self, call_id: object, is_error: object) -> None:
        if isinstance(call_id, str) and call_id in self.unavailable:
            tool = self.unavailable.pop(call_id)
            if is_error is not True:
                self.violation = f"agent ran tool {tool!r}, which it does not have"

    def load(self, name: str | None) -> None:
        if name and name not in self.loaded:
            self.loaded.append(name)


@dataclass(frozen=True)
class RunSpec:
    query: str
    target: SkillName
    skills_root: Path
    names: tuple[SkillName, ...]
    model: str | None
    timeout: float


def skill_from_path(path: object, skills_root: Path) -> str | None:
    if not isinstance(path, str):
        return None
    if path.startswith("skill://"):
        return path.removeprefix("skill://").split("/", 1)[0] or None
    p = Path(path)
    for root in (skills_root, skills_root.resolve()):
        if p.is_relative_to(root):
            parts = p.relative_to(root).parts
            return parts[0] if parts else None
    return None


class Adapter(Protocol):
    name: str

    def prepare(self, scratch: Path) -> None:
        """Resolve the binary and write shared config files once, before any run."""

    def command(self, spec: RunSpec) -> list[str]: ...

    def observe(self, event: dict, spec: RunSpec, state: RunState) -> None: ...


def find_binary(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"error: {name} is not on PATH")
    return path


class OmpAdapter:
    """omp in print mode with JSON events.

    --no-tools loads no MCP servers, LSP, extensions (hooks included), custom tools
    or memory; --tools read leaves the read tool only. The advisor is switched off
    through a config overlay. A call to any other tool must come back as an error,
    or the run is an isolation violation.
    """

    name = "omp"
    allowed_tools = frozenset({"read"})

    def prepare(self, scratch: Path) -> None:
        self.binary = find_binary("omp")
        self.overlay = scratch / "omp-overlay.yml"
        self.overlay.write_text("advisor:\n  enabled: false\n", encoding="utf-8")

    def command(self, spec: RunSpec) -> list[str]:
        cmd = [
            self.binary, "-p", "--mode", "json", "--no-session", "--no-title",
            "--no-rules", "--no-context-files", "--no-extensions", "--no-lsp",
            "--no-tools", "--tools", "read", "--no-skills",
            "--config", str(self.overlay), "--max-time", str(int(spec.timeout)),
        ]
        for name in spec.names:
            cmd += ["--skill", str(spec.skills_root / name)]
        if spec.model:
            cmd += ["--model", spec.model]
        return [*cmd, "--", spec.query]

    def observe(self, event: dict, spec: RunSpec, state: RunState) -> None:
        match event.get("type"):
            case "tool_execution_start":
                tool = event.get("toolName")
                if tool not in self.allowed_tools:
                    state.call_unavailable(event.get("toolCallId"), tool)
                    return
                state.load(skill_from_path((event.get("args") or {}).get("path"), spec.skills_root))
            case "tool_execution_end":
                state.result_of(event.get("toolCallId"), event.get("isError"))
            case "message_end":
                message = event.get("message") or {}
                if message.get("role") != "assistant":
                    return
                state.model = message.get("model") or state.model
                if message.get("stopReason") in ("error", "aborted") or message.get("errorMessage"):
                    state.error = f"provider error: {message.get('errorMessage') or message.get('stopReason')}"
            case "turn_end":
                state.turns += 1
            case "agent_end":
                state.finished = True


class ClaudeAdapter:
    """Claude Code in print mode with stream-json events.

    --setting-sources project, run from an empty directory, loads no user hooks,
    plugins, permissions or skills; --strict-mcp-config with an empty config loads
    no MCP servers; --tools Read,Skill leaves only those tools, and dontAsk denies
    any Skill call outside the catalogue (Claude Code's bundled skills). The init
    event and hook events are checked on every run, and a call to any other tool
    must come back as an error.
    """

    name = "claude"
    allowed_tools = frozenset({"Read", "Skill"})

    def prepare(self, scratch: Path) -> None:
        self.binary = find_binary("claude")
        self.mcp = scratch / "claude-mcp.json"
        self.mcp.write_text('{"mcpServers": {}}\n', encoding="utf-8")

    def command(self, spec: RunSpec) -> list[str]:
        catalogue_dir = spec.skills_root.parent.parent  # the directory holding .claude/skills
        cmd = [
            self.binary, "-p", "--output-format", "stream-json", "--verbose",
            "--include-hook-events", "--no-session-persistence",
            "--setting-sources", "project", "--strict-mcp-config", "--mcp-config", str(self.mcp),
            "--tools", "Read,Skill", "--add-dir", str(catalogue_dir),
            "--permission-mode", "dontAsk", "--permission-prompts", "none",
            "--allowedTools", ",".join(f"Skill({n})" for n in spec.names),
        ]
        if spec.model:
            cmd += ["--model", spec.model.removeprefix("anthropic/")]
        return [*cmd, "--", spec.query]

    def observe(self, event: dict, spec: RunSpec, state: RunState) -> None:
        kind, subtype = event.get("type"), event.get("subtype")
        if kind == "system" and isinstance(subtype, str) and subtype.startswith("hook_"):
            state.violation = f"hook ran: {event.get('hook_name')}"
        elif kind == "system" and subtype == "init":
            tools = set(event.get("tools") or [])
            plugins = [p.get("name") for p in event.get("plugins") or [] if p.get("path") != "builtin"]
            if extra := tools - self.allowed_tools:
                state.violation = f"agent has tools {sorted(extra)}"
            elif event.get("mcp_servers"):
                state.violation = f"agent has MCP servers {event['mcp_servers']}"
            elif plugins:
                state.violation = f"agent has plugins {plugins}"
            elif spec.target not in (event.get("skills") or []):
                state.error = f"agent did not load {spec.target} into its catalogue"
            state.model = event.get("model")
        elif kind == "assistant":
            if event.get("error"):
                state.error = f"provider error: {event['error']}"
                return
            message = event.get("message") or {}
            if message.get("id"):
                state.responses.add(message["id"])
            for block in message.get("content") or []:
                if block.get("type") != "tool_use":
                    continue
                tool, args = block.get("name"), block.get("input") or {}
                if tool not in self.allowed_tools:
                    state.call_unavailable(block.get("id"), tool)
                elif tool == "Skill":
                    state.load(str(args.get("skill") or "").lstrip("/") or None)
                else:
                    state.load(skill_from_path(args.get("file_path"), spec.skills_root))
        elif kind == "user":
            # A tool result means every model response so far has completed: one turn each.
            content = (event.get("message") or {}).get("content")
            results = [b for b in content if b.get("type") == "tool_result"] if isinstance(content, list) else []
            for block in results:
                state.result_of(block.get("tool_use_id"), block.get("is_error"))
            if results:
                state.turns = len(state.responses)
        elif kind == "result":
            state.finished = True
            if event.get("is_error") or subtype != "success":
                state.error = f"agent result {subtype}: {str(event.get('result') or '')[:200]}"


ADAPTERS: dict[str, Adapter] = {"omp": OmpAdapter(), "claude": ClaudeAdapter()}


# ── Running ──────────────────────────────────────────────────────────────────


@dataclass
class RunResult:
    outcome: Outcome
    loaded: list[str]
    turns: int
    seconds: float
    model: str | None
    error: str | None = None
    first_error: str | None = None  # the error a retry replaced


def kill_group(proc: subprocess.Popen) -> None:
    """Stop the process and everything in its process group."""
    for sig, wait in ((signal.SIGTERM, KILL_GRACE_SECONDS), (signal.SIGKILL, None)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            break
        try:
            proc.wait(timeout=wait)
            # The leader is gone; make sure no group member outlives it.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            return
        except subprocess.TimeoutExpired:
            continue
    proc.wait()


class Runner:
    def __init__(self, adapter: Adapter, scratch: Path, max_turns: int) -> None:
        self.adapter = adapter
        self.scratch = scratch
        self.max_turns = max_turns
        self.stopping = threading.Event()
        self._lock = threading.Lock()
        self._live: set[subprocess.Popen] = set()

    def stop_all(self) -> None:
        with self._lock:
            self.stopping.set()
            live = list(self._live)
        for proc in live:
            kill_group(proc)

    def run(self, spec: RunSpec) -> RunResult:
        result = self._run_once(spec)
        if result.outcome is Outcome.ERROR and not self.stopping.is_set():
            first = result.error
            result = self._run_once(spec)
            result.first_error = first
        return result

    def _run_once(self, spec: RunSpec) -> RunResult:
        start = time.monotonic()
        state = RunState()
        if self.stopping.is_set():
            return RunResult(Outcome.ERROR, [], 0, 0.0, None, "interrupted")
        workdir = Path(tempfile.mkdtemp(prefix="run-", dir=self.scratch / "runs"))
        stderr = tempfile.TemporaryFile(dir=self.scratch)
        timed_out = threading.Event()
        proc: subprocess.Popen | None = None
        try:
            cmd = self.adapter.command(spec)
            with self._lock:
                if self.stopping.is_set():
                    return RunResult(Outcome.ERROR, [], 0, 0.0, None, "interrupted")
                proc = subprocess.Popen(
                    cmd, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=stderr, start_new_session=True, text=True, encoding="utf-8",
                    errors="replace",
                )
                self._live.add(proc)

            def on_timeout() -> None:
                timed_out.set()
                kill_group(proc)

            def on_exit() -> None:
                # A leftover child can hold stdout open after the agent exits; end the
                # group so the reader sees EOF. Output already in the pipe is still read.
                proc.wait()
                kill_group(proc)

            timer = threading.Timer(spec.timeout, on_timeout)
            timer.daemon = True
            timer.start()
            threading.Thread(target=on_exit, daemon=True).start()
            try:
                for line in proc.stdout:
                    if not (line := line.strip()):
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        state.error = f"unparseable output: {line[:200]!r}"
                        break
                    if not isinstance(event, dict):
                        state.error = f"unexpected output: {line[:200]!r}"
                        break
                    self.adapter.observe(event, spec, state)
                    if (
                        state.violation
                        or state.error
                        or spec.target in state.loaded
                        or state.finished
                        or state.turns >= self.max_turns
                    ):
                        break
            finally:
                timer.cancel()
                kill_group(proc)
            return self._result(spec, state, proc, timed_out.is_set(), stderr, time.monotonic() - start)
        except OSError as e:
            return RunResult(Outcome.ERROR, [], 0, time.monotonic() - start, None, f"cannot start agent: {e}")
        finally:
            if proc is not None:
                with self._lock:
                    self._live.discard(proc)
                proc.stdout.close()
            stderr.close()
            shutil.rmtree(workdir, ignore_errors=True)

    def _result(
        self, spec: RunSpec, state: RunState, proc: subprocess.Popen, timed_out: bool, stderr, seconds: float
    ) -> RunResult:
        def done(outcome: Outcome, error: str | None = None) -> RunResult:
            return RunResult(outcome, state.loaded, state.turns, round(seconds, 1), state.model, error)

        if state.violation:
            return done(Outcome.ERROR, f"isolation violation: {state.violation}")
        if spec.target in state.loaded:
            return done(Outcome.TRIGGERED)
        if self.stopping.is_set():
            return done(Outcome.ERROR, "interrupted")
        if state.error:
            return done(Outcome.ERROR, state.error)
        if timed_out:
            return done(Outcome.ERROR, f"timed out after {spec.timeout:g}s")
        if state.finished or state.turns >= self.max_turns:
            return done(Outcome.NOT_TRIGGERED)
        stderr.seek(0)
        tail = stderr.read()[-400:].decode("utf-8", "replace").strip()
        detail = f": {tail}" if tail else ""
        return done(Outcome.ERROR, f"agent exited with status {proc.returncode} before finishing{detail}")


# ── Reporting ────────────────────────────────────────────────────────────────


@dataclass
class QueryResult:
    skill: str
    query: EvalQuery
    runs: list[RunResult] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(r.outcome is Outcome.ERROR for r in self.runs)

    @property
    def triggers(self) -> int:
        return sum(r.outcome is Outcome.TRIGGERED for r in self.runs)

    @property
    def rate(self) -> float | None:
        valid = len(self.runs) - self.errors
        return self.triggers / valid if valid else None

    def status(self, threshold: float) -> str:
        if self.errors:
            return "ERROR"
        return "PASS" if (self.rate >= threshold) == self.query.should_trigger else "FAIL"

    def others(self) -> Counter[str]:
        return Counter(name for r in self.runs for name in r.loaded if name != self.skill)


def _ratio(num: int, den: int) -> str:
    return f"{num / den:.2f}" if den else "n/a"


def report(results: list[QueryResult], threshold: float) -> tuple[int, int]:
    """Print the results; return (failed, errored) query counts."""
    failed = errored = 0
    by_skill: dict[str, list[QueryResult]] = {}
    for r in results:
        by_skill.setdefault(r.skill, []).append(r)
    for skill, rows in by_skill.items():
        models = sorted({run.model for r in rows for run in r.runs if run.model})
        print(f"\n== {skill}  (model: {', '.join(models) or 'unknown'})")
        for r in rows:
            status = r.status(threshold)
            rate = "  -  " if r.rate is None else f"{r.rate:.2f}"
            valid = len(r.runs) - r.errors
            label = "+" if r.query.should_trigger else "-"
            split = "train" if r.query.split == "train" else "valid"
            print(f"{status:5} {rate} ({r.triggers}/{valid})  {split}  {label}  {r.query.query}")
            if status == "FAIL":
                others = r.others()
                what = "loaded instead" if r.query.should_trigger else "also loaded"
                listed = ", ".join(f"{n}×{c}" for n, c in others.most_common()) or "none"
                print(f"{'':25}{what}: {listed}")
            if status == "ERROR":
                for run in r.runs:
                    if run.outcome is Outcome.ERROR:
                        print(f"{'':25}error: {run.error}")
        for split in SPLITS:
            subset = [r for r in rows if r.query.split == split]
            if not subset:
                continue
            graded = [r for r in subset if not r.errors]
            passed = sum(r.status(threshold) == "PASS" for r in graded)
            tp = sum(r.query.should_trigger and r.rate >= threshold for r in graded)
            fp = sum(not r.query.should_trigger and r.rate >= threshold for r in graded)
            positives = sum(r.query.should_trigger for r in graded)
            errs = len(subset) - len(graded)
            print(
                f"{split}: {passed}/{len(subset)} passed"
                + (f", {errs} errored" if errs else "")
                + f"  precision {_ratio(tp, tp + fp)}  recall {_ratio(tp, positives)}"
            )
        failed += sum(r.status(threshold) == "FAIL" for r in rows)
        errored += sum(r.status(threshold) == "ERROR" for r in rows)
    if len(by_skill) > 1:
        total = len(results)
        print(f"\nall skills: {total - failed - errored}/{total} passed, {failed} failed, {errored} errored")
    return failed, errored


def write_json(path: Path, args: argparse.Namespace, results: list[QueryResult]) -> None:
    payload = {
        "agent": args.agent,
        "model": args.model,
        "runs": args.runs,
        "threshold": args.threshold,
        "max_turns": args.max_turns,
        "description": args.description,
        "queries": [
            {
                "skill": r.skill,
                **asdict(r.query),
                "status": r.status(args.threshold),
                "trigger_rate": r.rate,
                "runs": [asdict(run) for run in r.runs],
            }
            for r in results
        ],
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ── run command ──────────────────────────────────────────────────────────────


def select(queries: list[EvalQuery], split: str, limit: int | None) -> list[EvalQuery]:
    chosen = [q for q in queries if split == "all" or q.split == split]
    if limit is None:
        return chosen
    pos = [q for q in chosen if q.should_trigger]
    neg = [q for q in chosen if not q.should_trigger]
    picked: list[EvalQuery] = []
    while len(picked) < limit and (pos or neg):
        for pool in (pos, neg):
            if pool and len(picked) < limit:
                picked.append(pool.pop(0))
    return picked


def read_description(value: str) -> str:
    if value.startswith("@"):
        return Path(value[1:]).expanduser().read_text(encoding="utf-8").strip()
    return value.strip()


def cmd_run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    available = sorted(p.stem for p in SETS_DIR.glob("*.json"))
    if args.all == bool(args.skills):
        parser.error("name the skills to evaluate or pass --all (not both)")
    skills = available if args.all else args.skills
    if unknown := [s for s in skills if s not in available]:
        parser.error(f"no eval set for {', '.join(unknown)}; have {', '.join(available)}")
    candidate = None
    if args.description is not None:
        if len(skills) != 1:
            parser.error("--description tests one skill; name exactly one")
        text = read_description(args.description)
        if problems := description_problems(text):
            parser.error(f"--description: {problems[0]}")
        candidate = (SkillName(skills[0]), text)
    for name, value in (("--runs", args.runs), ("--jobs", args.jobs), ("--max-turns", args.max_turns)):
        if value < 1:
            parser.error(f"{name} must be at least 1")
    if not 0 < args.threshold <= 1:
        parser.error("--threshold must be in (0, 1]")

    catalogue = build_catalogue(args.installed.expanduser())
    adapter = ADAPTERS[args.agent]
    plan = [(skill, q) for skill in skills for q in select(load_set(skill), args.split, args.limit)]
    print(
        f"{adapter.name}: {len(plan)} queries × {args.runs} runs, catalogue of {len(catalogue)} skills"
        + (f", candidate description for {skills[0]}" if candidate else ""),
        file=sys.stderr,
    )

    signal.signal(signal.SIGINT, _raise_interrupt)
    signal.signal(signal.SIGTERM, _raise_interrupt)
    with tempfile.TemporaryDirectory(prefix="skill-triggers-") as tmp:
        scratch = Path(tmp)
        (scratch / "runs").mkdir()
        skills_root = materialize(catalogue, scratch / "catalogue", candidate)
        names = tuple(catalogue)
        adapter.prepare(scratch)
        runner = Runner(adapter, scratch, args.max_turns)
        results = {(skill, q.query): QueryResult(skill, q) for skill, q in plan}
        pool = ThreadPoolExecutor(max_workers=args.jobs)
        try:
            futures = {
                pool.submit(
                    runner.run, RunSpec(q.query, SkillName(skill), skills_root, names, args.model, args.timeout)
                ): (skill, q.query)
                for skill, q in plan
                for _ in range(args.runs)
            }
            for done, future in enumerate(as_completed(futures), 1):
                results[futures[future]].runs.append(future.result())
                if sys.stderr.isatty():
                    print(f"\r{done}/{len(futures)} runs", end="", file=sys.stderr, flush=True)
            if sys.stderr.isatty():
                print(file=sys.stderr)
        except KeyboardInterrupt:
            print("\ninterrupted; stopping agents", file=sys.stderr)
            runner.stop_all()
            pool.shutdown(wait=True, cancel_futures=True)
            return EXIT_INTERRUPTED
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

    ordered = list(results.values())
    failed, errored = report(ordered, args.threshold)
    if args.json:
        write_json(args.json, args, ordered)
    if errored:
        return EXIT_ERROR
    return EXIT_FAILED if failed else EXIT_OK


def _raise_interrupt(*_: object) -> None:
    # Ignore repeats (a second Ctrl-C, or uv forwarding the signal too) so cleanup runs once.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="validate eval sets and descriptions offline")
    run = sub.add_parser("run", help="measure trigger rates with a live agent")
    run.add_argument("skills", nargs="*", help="skills to evaluate")
    run.add_argument("--all", action="store_true", help="evaluate every skill with an eval set")
    run.add_argument("--split", choices=("train", "validation", "all"), default="all")
    run.add_argument("--runs", type=int, default=3, help="runs per query (default 3)")
    run.add_argument("--threshold", type=float, default=0.5, help="trigger-rate threshold (default 0.5)")
    run.add_argument("--jobs", type=int, default=4, help="parallel agent processes (default 4)")
    run.add_argument("--timeout", type=float, default=120, help="seconds per run (default 120)")
    run.add_argument("--max-turns", type=int, default=3, help="turns before a run ends untriggered (default 3)")
    run.add_argument("--agent", choices=sorted(ADAPTERS), default="omp")
    run.add_argument("--model", help="model (default: the agent's configured default)")
    run.add_argument("--description", metavar="TEXT|@FILE", help="candidate description for one skill")
    run.add_argument("--installed", type=Path, default=DEFAULT_INSTALLED, help="installed skills directory")
    run.add_argument("--limit", type=int, help="first N queries, alternating classes")
    run.add_argument("--json", type=Path, metavar="FILE", help="write full results to FILE")
    args = parser.parse_args()
    if args.command == "check":
        return cmd_check(args)
    return cmd_run(args, run)


if __name__ == "__main__":
    sys.exit(main())
