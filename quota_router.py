#!/usr/bin/env python3
"""Local, free-engine quota router. Uses only the Python standard library."""

import argparse
import os
import html
import json
import re
import shutil
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parent
QUEUE_ROOT = Path(os.environ.get("QUOTA_ROUTER_QUEUE_ROOT", "queue")).expanduser()
STATE_FILE = ROOT / "engines.json"
LOG_FILE = ROOT / "routing.log"
TASK_TYPES = ("build", "research", "simple")
ENGINE_SEEDS = (
    {
        "name": "copilot",
        "suitable_task_types": list(TASK_TYPES),
        "quota_state": "free",
        "used_today": None,
        "remaining_today": None,
        "known_reset_time": None,
        "working_dir": str(QUEUE_ROOT / "work" / "copilot"),
        "runner_path": None,
        "last_health_result": None,
        "last_health_timestamp": None,
        "last_run_result": None,
    },
    {
        "name": "fcc",
        "model": "nemotron-3-ultra",
        "suitable_task_types": ["build", "research", "simple"],
        "quota_state": "free",
        "used_today": None,
        "remaining_today": None,
        "known_reset_time": None,
        "working_dir": str(QUEUE_ROOT / "work" / "fcc"),
        "runner_path": None,
        "last_health_result": None,
        "last_health_timestamp": None,
        "last_run_result": None,
    },
    {
        "name": "agy",
        "suitable_task_types": ["build", "research", "simple"],
        "quota_state": "unknown",
        "used_today": None,
        "remaining_today": None,
        "known_reset_time": None,
        "working_dir": str(QUEUE_ROOT / "work" / "agy"),
        "runner_path": None,
        "last_health_result": None,
        "last_health_timestamp": None,
        "last_run_result": None,
    },
    {
        "name": "ember",
        "suitable_task_types": ["build", "research", "simple"],
        "quota_state": "unknown",
        "used_today": None,
        "remaining_today": None,
        "known_reset_time": None,
        "working_dir": str(QUEUE_ROOT / "work" / "ember"),
        "runner_path": None,
        "last_health_result": None,
        "last_health_timestamp": None,
        "last_run_result": None,
    },
    {
        "name": "gemini",
        "suitable_task_types": ["build", "research", "simple"],
        "quota_state": "unknown",
        "used_today": None,
        "remaining_today": None,
        "known_reset_time": None,
        "working_dir": str(QUEUE_ROOT / "work" / "gemini"),
        "runner_path": None,
        "last_health_result": None,
        "last_health_timestamp": None,
        "last_run_result": None,
    },
)


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def seed_state():
    return {
        "schema_version": 1,
        "engines": [dict(engine) for engine in ENGINE_SEEDS],
        "last_verification": None,
        "verification_history": [],
        "active_tasks": [],
    }


def save_state(state, path=STATE_FILE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def load_state(path=STATE_FILE):
    path = Path(path)
    if not path.exists():
        state = seed_state()
        save_state(state, path)
        return state
    with path.open("r", encoding="utf-8") as handle:
        state = json.load(handle)
    if not isinstance(state.get("engines"), list):
        raise ValueError("Invalid engines.json: 'engines' must be a list")
    state.setdefault("last_verification", None)
    state.setdefault("verification_history", [])
    state.setdefault("active_tasks", [])
    return state


def append_log(message, log_path=LOG_FILE):
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("{} {}\n".format(timestamp(), message.replace("\n", " ")))


def engine_map(state):
    return {entry["name"]: entry for entry in state["engines"]}


def _engine_matches(text, engine_name):
    lowered = text.lower()
    aliases = {"fcc": ("fcc", "nvidia"), "agy": ("agy", "antigravity")}
    terms = aliases.get(engine_name, (engine_name,))
    return any(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", lowered)
               for term in terms)


def find_runner(engine_name, queue_root=QUEUE_ROOT):
    """Find a runner by filename only; never execute or read runner scripts."""
    root = Path(queue_root)
    if not root.is_dir():
        return None
    allowed = {".ps1", ".py", ".cmd", ".bat", ".exe"}
    try:
        candidates = sorted(
            (path for path in root.rglob("*")
             if path.is_file() and path.suffix.lower() in allowed
             and _engine_matches(path.name, engine_name)
             and any(word in path.stem.lower() for word in ("runner", "worker", "run"))),
            key=lambda path: str(path).lower(),
        )
    except OSError:
        return None
    return str(candidates[0]) if candidates else None


def _task_engine(path, engine_name):
    """Read only the task's engine header; task bodies are not logged or displayed."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for _ in range(24):
                line = handle.readline()
                if not line or not line.strip():
                    break
                match = re.match(r"\s*engine\s*:\s*([a-z0-9_-]+)", line, re.I)
                if match:
                    return match.group(1).lower() == engine_name.lower()
    except OSError:
        return False
    return _engine_matches(path.name, engine_name)


def recent_evidence(engine_name, queue_root=QUEUE_ROOT, hours=24):
    root = Path(queue_root)
    evidence = {"done": 0, "failed": 0}
    cutoff = datetime.now().timestamp() - hours * 3600
    if not root.is_dir():
        return evidence
    # Scan done/ and failed/ subfolders directly (queue format: done/<task-id>/, failed/<task-id>/)
    for category, folder_name in (("done", "done"), ("failed", "failed")):
        folder = root / folder_name
        if not folder.is_dir():
            continue
        try:
            for task_folder in folder.iterdir():
                if not task_folder.is_dir():
                    continue
                # Check if task folder has summary.txt with engine line or task file
                task_files = list(task_folder.iterdir())
                matched = False
                for task_file in task_files:
                    if task_file.is_file() and task_file.stat().st_mtime >= cutoff:
                        # Check summary.txt first for engine line
                        if task_file.name == "summary.txt":
                            try:
                                content = task_file.read_text(encoding="utf-8", errors="replace")
                                # summary.txt format: line 1 is "DONE <id> <title>"
                                # Check if engine matches from task file in same folder
                                for tf in task_files:
                                    if tf.is_file() and tf.name.endswith('.md'):
                                        if _task_engine(tf, engine_name):
                                            matched = True
                                            break
                            except OSError:
                                pass
                        elif task_file.name.endswith('.md'):
                            # Check task file directly for engine header
                            if _task_engine(task_file, engine_name):
                                matched = True
                        if matched:
                            break
                if matched:
                    evidence[category] += 1
        except OSError:
            continue
    return evidence


def health_check(state, queue_root=QUEUE_ROOT, log_path=LOG_FILE, state_path=STATE_FILE):
    results = []
    for engine in state["engines"]:
        try:
            runner = find_runner(engine["name"], queue_root)
            evidence = recent_evidence(engine["name"], queue_root)
            if not Path(queue_root).is_dir():
                result = "queue_unavailable"
            elif not runner:
                result = "runner_missing"
            elif evidence["done"] + evidence["failed"] == 0:
                result = "no_recent_evidence"
            else:
                result = "live"
            check_error = None
        except OSError as exc:
            runner = None
            evidence = {"done": 0, "failed": 0}
            result = "check_error"
            check_error = type(exc).__name__
        checked_at = timestamp()
        engine["runner_path"] = runner
        engine["last_health_result"] = {
            "result": result,
            "runner_present": bool(runner),
            "evidence": evidence,
            "error": check_error,
        }
        engine["last_health_timestamp"] = checked_at
        line = "{}: result={}, runner={}, recent_done={}, recent_failed={}".format(
            engine["name"], result, runner or "none", evidence["done"], evidence["failed"]
        )
        append_log("HEALTH " + line, log_path)
        results.append(line)
    save_state(state, state_path)
    return results


def _has_runner(engine, queue_root):
    runner = find_runner(engine["name"], queue_root)
    engine["runner_path"] = runner
    return bool(runner)


def _eligible_engines(state, task_type, queue_root):
    selected = []
    for engine in state["engines"]:
        if task_type not in engine.get("suitable_task_types", []):
            continue
        quota = engine.get("quota_state", "unknown")
        if quota != "free":
            continue
        if not _has_runner(engine, queue_root):
            continue
        selected.append(engine)
    return selected


def _recheck_time(state):
    now = datetime.now().astimezone()
    resets = []
    for engine in state["engines"]:
        if engine.get("quota_state") != "zero" or not engine.get("known_reset_time"):
            continue
        try:
            reset = datetime.fromisoformat(engine["known_reset_time"])
            if reset.tzinfo is None:
                reset = reset.replace(tzinfo=now.tzinfo)
            if reset > now:
                resets.append(reset)
        except ValueError:
            continue
    return min(resets).isoformat(timespec="minutes") if resets else (
        now + timedelta(minutes=15)
    ).isoformat(timespec="minutes")


def route_task(state, spec_path, task_type, expected_artifact, dry_run=False,
               queue_root=QUEUE_ROOT, project_root=ROOT, log_path=LOG_FILE,
               state_path=STATE_FILE, excluded_engines=(), task_id=None,
               failover_reason=None):
    spec_path = Path(spec_path).expanduser().resolve()
    if not spec_path.is_file():
        raise FileNotFoundError("Spec file not found: {}".format(spec_path))
    if task_type not in TASK_TYPES:
        raise ValueError("Unsupported task type: {}".format(task_type))

    candidates = [
        engine for engine in _eligible_engines(state, task_type, queue_root)
        if engine["name"] not in excluded_engines
    ]
    task_id = task_id or uuid.uuid4().hex[:12]
    if not candidates:
        recheck_at = _recheck_time(state)
        result = {"status": "waiting", "task_id": task_id, "recheck_at": recheck_at}
        append_log(
            "WAIT task={} type={} reason=no free suitable engine; recheck_at={}".format(
                task_id, task_type, recheck_at
            ),
            log_path,
        )
        for task in state["active_tasks"]:
            if task["task_id"] == task_id:
                task["status"] = "waiting"
                task["recheck_at"] = recheck_at
        save_state(state, state_path)
        return result

    engine = candidates[0]
    working_dir = Path(engine["working_dir"])
    working_dir.mkdir(parents=True, exist_ok=True)
    copied_spec = working_dir / "spec-{}{}".format(task_id, spec_path.suffix or ".txt")
    shutil.copy2(str(spec_path), str(copied_spec))
    # Build queue task format per queue-README:
    # filename: YYYYMMDD-HHMM-<slug>.md
    # first line: # Task: <title>
    # headers: engine:, code_only: true, decomp: complete, research_ref:, working_dir:, timeout_minutes: 30
    # separator: ---
    # body: instruct to read spec at research_ref, create artifact at expected_artifact, iron rules
    now = datetime.now().astimezone()
    timestamp_str = now.strftime("%Y%m%d-%H%M")
    # Create slug from spec name (without extension, lowercase, hyphens only)
    spec_slug = re.sub(r'[^a-z0-9-]+', '-', spec_path.stem.lower()).strip('-')
    task_name = "{}-{}.md".format(timestamp_str, spec_slug)
    # Task title from spec name
    task_title = spec_path.stem.replace('_', ' ').replace('-', ' ')
    task_text = (
        "# Task: {title}\n"
        "engine: {engine}\n"
        "code_only: true\n"
        "decomp: complete\n"
        "research_ref: {research_ref}\n"
        "working_dir: {working_dir}\n"
        "timeout_minutes: 30\n"
        "---\n"
        "Read the copied specification at {research_ref} and create the expected artifact at {expected_artifact}. "
        "Iron rules: use free engines only, no external messages, no screen interaction.\n"
    ).format(
        title=task_title,
        engine=engine["name"],
        research_ref=str(copied_spec),
        working_dir=str(working_dir),
        expected_artifact=str(Path(expected_artifact).expanduser().resolve()),
    )
    if dry_run:
        task_path = Path(project_root) / "dry-run" / task_name
    else:
        task_path = Path(queue_root) / "inbox" / task_name
    task_path.parent.mkdir(parents=True, exist_ok=True)
    task_path.write_text(task_text, encoding="utf-8")

    reason = failover_reason or "first free suitable engine with a discovered queue runner"
    append_log(
        "{} task={} type={} engine={} reason={} spec_copy={} task_file={} dry_run={}".format(
            "FAILOVER" if failover_reason else "ROUTE",
            task_id, task_type, engine["name"], reason, copied_spec, task_path, dry_run
        ),
        log_path,
    )
    task_record = next(
        (task for task in state["active_tasks"] if task["task_id"] == task_id), None
    )
    if task_record is None:
        task_record = {
            "task_id": task_id,
            "task_type": task_type,
            "expected_artifact": str(Path(expected_artifact).expanduser().resolve()),
            "attempts": [],
        }
        state["active_tasks"].append(task_record)
    task_record.update({
        "spec_copy": str(copied_spec),
        "status": "queued",
        "task_file": str(task_path),
        "recheck_at": None,
        "dry_run": dry_run,
    })
    if engine["name"] not in task_record["attempts"]:
        task_record["attempts"].append(engine["name"])
    save_state(state, state_path)
    return {
        "status": "queued" if not dry_run else "dry_run",
        "task_id": task_id,
        "engine": engine["name"],
        "spec_copy": str(copied_spec),
        "task_file": str(task_path),
        "candidates": [candidate["name"] for candidate in candidates],
    }


def record_verification(state, expected_artifact, engine_name=None, log_path=LOG_FILE,
                        state_path=STATE_FILE, queue_root=QUEUE_ROOT,
                        project_root=ROOT):
    path = Path(expected_artifact).expanduser()
    exists = path.is_file()
    nonempty = exists and path.stat().st_size > 0
    passed = exists and nonempty
    checked_at = timestamp()
    result = {
        "timestamp": checked_at,
        "expected_artifact": str(path.resolve()),
        "engine": engine_name,
        "result": "verified" if passed else "falsedone",
        "exists": exists,
        "nonempty": nonempty,
    }
    state["last_verification"] = result
    state.setdefault("verification_history", []).append(result)
    state["verification_history"] = state["verification_history"][-100:]
    if engine_name in engine_map(state):
        engine_map(state)[engine_name]["last_run_result"] = result["result"]
    append_log(
        "VERIFY engine={} artifact={} result={} exists={} nonempty={}".format(
            engine_name or "unspecified", result["expected_artifact"],
            result["result"], exists, nonempty
        ),
        log_path,
    )
    tracked_task = next(
        (task for task in state["active_tasks"]
         if Path(task.get("expected_artifact", "")).resolve() == path.resolve()
         and task.get("status") in ("queued", "running", "waiting")),
        None,
    )
    if tracked_task and passed:
        tracked_task["status"] = "verified"
    elif tracked_task:
        tracked_task["status"] = "falsedone"
    save_state(state, state_path)
    if tracked_task and not passed and not tracked_task.get("dry_run", False):
        attempted = tracked_task.get("attempts", [])
        failed_engine = engine_name or (attempted[-1] if attempted else None)
        if failed_engine and failed_engine not in attempted:
            attempted.append(failed_engine)
        append_log(
            "FAILOVER task={} from={} reason=falsedone; selecting next free suitable engine".format(
                tracked_task["task_id"], failed_engine or "unknown"
            ),
            log_path,
        )
        fallback = route_task(
            state,
            tracked_task["spec_copy"],
            tracked_task["task_type"],
            tracked_task["expected_artifact"],
            queue_root=queue_root,
            project_root=project_root,
            log_path=log_path,
            state_path=state_path,
            excluded_engines=attempted,
            task_id=tracked_task["task_id"],
            failover_reason="previous engine {} returned done without artifact".format(
                failed_engine or "unknown"
            ),
        )
        result["failover"] = fallback
    return passed, result


def _queue_counts(queue_root=QUEUE_ROOT):
    counts = {"inbox": None, "running": None, "done": None, "failed": None}
    root = Path(queue_root)
    if not root.is_dir():
        return counts
    categories = {
        "inbox": ("inbox",),
        "running": ("running", "in_progress", "in-progress"),
        "done": ("done", "completed"),
        "failed": ("failed", "error", "errors"),
    }
    try:
        folders = list(root.iterdir())
    except OSError:
        return counts
    for category, names in categories.items():
        matching = [folder for folder in folders
                    if folder.is_dir() and folder.name.lower() in names]
        counts[category] = 0
        for folder in matching:
            try:
                counts[category] += sum(1 for _ in folder.iterdir())
            except OSError:
                counts[category] = None
                break
    return counts


def _quota_number(value):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return str(value)
    return None


def generate_page(state, output_path=None, queue_root=QUEUE_ROOT, log_path=LOG_FILE):
    output_path = Path(output_path or ROOT / "status.html")
    counts = _queue_counts(queue_root)
    try:
        log_lines = Path(log_path).read_text(encoding="utf-8").splitlines()[-80:]
    except FileNotFoundError:
        log_lines = []
    except OSError as exc:
        log_lines = ["Unable to read routing log: {}".format(exc)]

    engine_cards = []
    for engine in state["engines"]:
        health = engine.get("last_health_result") or {}
        used_today = _quota_number(engine.get("used_today"))
        remaining_today = _quota_number(engine.get("remaining_today"))
        if remaining_today is None and engine.get("quota_state") == "zero":
            remaining_today = "0"
        engine_cards.append(
            "<article class=\"card\"><h3>{}</h3><dl>"
            "<dt>מכסה</dt><dd>{}</dd><dt>בשימוש היום</dt><dd>{}</dd>"
            "<dt>נותרו היום</dt><dd>{}</dd><dt>מתאים ל</dt><dd>{}</dd>"
            "<dt>איפוס</dt><dd>{}</dd><dt>בדיקת חיים אחרונה</dt><dd>{} ({})</dd>"
            "<dt>ריצה אחרונה</dt><dd>{}</dd></dl></article>".format(
                html.escape(engine["name"]),
                html.escape(engine.get("quota_state", "unknown")),
                html.escape(used_today if used_today is not None
                            else "לא ידוע (לא מתועד)"),
                html.escape(remaining_today if remaining_today is not None
                            else "לא ידוע (לא דווח)"),
                html.escape(", ".join(engine.get("suitable_task_types", []))),
                html.escape(str(engine.get("known_reset_time") or "לא ידוע")),
                html.escape(str(health.get("result") or "לא נבדק")),
                html.escape(str(engine.get("last_health_timestamp") or "—")),
                html.escape(str(engine.get("last_run_result") or "—")),
            )
        )
    last_verification = state.get("last_verification") or {}
    verification_text = "לא אומת עדיין"
    if last_verification:
        verification_text = "{} — {}".format(
            last_verification.get("timestamp", "time unknown"),
            last_verification.get("result", "unknown"),
        )
    log_html = "\n".join(html.escape(line) for line in log_lines) or "No routing entries yet."
    source_path = html.escape(Path("quota-router-hackathon.md").as_posix(), quote=True)
    readme_path = html.escape(Path("README.md").as_posix(), quote=True)
    def localized_count(value):
        return "לא ידוע" if value is None else str(value)

    page = """<!doctype html>
<html lang="he" dir="rtl" data-theme="system">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>מצב Quota Router</title>
<style>
:root{{color-scheme:light dark;--bg:#f4f6fb;--fg:#152033;--card:#fff;--line:#d5dbea;--accent:#175cd3}}
[data-theme="dark"]{{color-scheme:dark;--bg:#10151d;--fg:#edf2fa;--card:#1b2430;--line:#344255;--accent:#80b3ff}}
@media(prefers-color-scheme:dark){{[data-theme="system"]{{--bg:#10151d;--fg:#edf2fa;--card:#1b2430;--line:#344255;--accent:#80b3ff}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}}
header,main{{max-width:980px;margin:auto;padding:1rem}}header{{display:flex;gap:1rem;align-items:center;justify-content:space-between;flex-wrap:wrap}}
h1{{font-size:1.55rem;margin:.2rem 0}}a{{color:var(--accent)}}button,.tab{{font:inherit}}
.toolbar{{display:flex;gap:.5rem;align-items:center}}select,button{{padding:.5rem;border-radius:.5rem;border:1px solid var(--line);background:var(--card);color:var(--fg)}}
nav{{display:flex;gap:.5rem;overflow:auto;padding:.5rem 0;max-width:980px;margin:auto}}
.topic-nav{{max-width:980px;margin:auto;padding:0 1rem}}.topic-nav>summary{{padding:.45rem 0}}
.tab{{border:1px solid var(--line);border-radius:1rem;padding:.45rem .8rem;background:var(--card);color:var(--fg);white-space:nowrap;cursor:pointer}}
.panel{{display:none}}.panel.active{{display:block}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:.8rem}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:.8rem;padding:1rem;overflow-wrap:anywhere}}.card h3{{margin:.1rem 0 .6rem}}
dl{{display:grid;grid-template-columns:6.5rem 1fr;gap:.25rem .5rem;margin:0}}dt{{font-weight:650}}dd{{margin:0}}
pre{{direction:ltr;text-align:left;white-space:pre-wrap;overflow-wrap:anywhere;max-height:55vh;overflow:auto;font-size:.82rem}}
details{{margin:.6rem 0}}summary{{cursor:pointer;font-weight:650}}.links{{display:flex;gap:1rem;flex-wrap:wrap}}
</style></head>
<body>
<header><div><h1>Quota Router</h1><div>אימות אחרון: <strong>{verification}</strong></div></div>
<div class="toolbar"><label for="theme">ערכת נושא</label><select id="theme" aria-label="ערכת נושא">
<option value="system">מערכת</option><option value="light">בהיר</option><option value="dark">כהה</option>
</select></div></header>
<details class="topic-nav"><summary>ניווט</summary><nav aria-label="ניווט בדף המצב"><button class="tab" data-panel="overview">סקירה</button>
<button class="tab" data-panel="engines">מנועים</button><button class="tab" data-panel="tasks">תור משימות</button>
<button class="tab" data-panel="log">יומן ניתוב</button></nav></details>
<main>
<section id="overview" class="panel"><div class="grid">
<article class="card"><h2>פעילות בתור</h2><p>בתיבת נכנסות: {inbox}<br>בריצה: {running}<br>הושלמו: {done}<br>נכשלו: {failed}</p></article>
<article class="card"><h2>אימות</h2><p>{verification}</p></article>
<article class="card"><h2>מקורות</h2><div class="links"><a href="{source}">מפרט ההאקתון</a><a href="{readme}">README</a></div></article>
</div></section>
<section id="engines" class="panel"><div class="grid">{engine_cards}</div></section>
<section id="tasks" class="panel"><div class="card"><h2>ספירת משימות בתור</h2>
<p>בתיבת נכנסות: {inbox} · בריצה: {running} · הושלמו: {done} · נכשלו: {failed}</p>
<details><summary>איך נספרו המשימות?</summary><p>הספירה היא של פריטים בתיקיות התור המקומיות. אם התיקייה אינה נגישה, יוצג „לא ידוע”.</p></details>
</div></section>
<section id="log" class="panel"><article class="card"><h2>רשומות ניתוב אחרונות</h2><pre>{logs}</pre></article></section>
</main>
<script>
const root=document.documentElement, themeSelect=document.getElementById('theme');
const stored=localStorage.getItem('quota-router-theme');
const saved=['system','light','dark'].includes(stored)?stored:'system';
root.dataset.theme=saved;themeSelect.value=saved;
themeSelect.addEventListener('change',()=>{{root.dataset.theme=themeSelect.value;localStorage.setItem('quota-router-theme',themeSelect.value)}});
const tabs=[...document.querySelectorAll('.tab')], panels=[...document.querySelectorAll('.panel')];
function showPanel(id){{panels.forEach(p=>p.classList.toggle('active',p.id===id));tabs.forEach(t=>t.setAttribute('aria-selected',String(t.dataset.panel===id)))}}
tabs.forEach(t=>t.addEventListener('click',()=>showPanel(t.dataset.panel)));showPanel('overview');
</script></body></html>""".format(
        verification=html.escape(verification_text),
        inbox=localized_count(counts["inbox"]),
        running=localized_count(counts["running"]),
        done=localized_count(counts["done"]),
        failed=localized_count(counts["failed"]),
        engine_cards="".join(engine_cards),
        source=source_path,
        readme=readme_path,
        logs=log_html,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(page, encoding="utf-8")
    return output_path


def run_demo(state, project_root=ROOT, log_path=LOG_FILE, state_path=STATE_FILE):
    project_root = Path(project_root)
    output_path = project_root / "demo-output.txt"
    report_path = project_root / "demo-report.md"
    first_engine, second_engine = "copilot", "fcc"
    missing_artifact = project_root / "demo-first-engine-missing.txt"
    if missing_artifact.exists():
        missing_artifact.unlink()

    steps = []

    def note(message):
        entry = "{} {}".format(timestamp(), message)
        steps.append(entry)
        append_log("DEMO " + message, log_path)

    note("Started local-only simulation; no real queue task submitted.")
    note("Attempt 1 selected {} (free build engine).".format(first_engine))
    note("{} reported done but produced no artifact; verifying.".format(first_engine))
    passed, _ = record_verification(
        state, missing_artifact, first_engine, log_path=log_path, state_path=state_path
    )
    if passed:
        raise RuntimeError("Demo expected the first engine's artifact to be missing")
    note("Falsedone caught for {}; task failed over to {}.".format(
        first_engine, second_engine
    ))
    output_path.write_text(
        "Quota Router local demo artifact\n"
        "Generated by simulated free engine: {}\n".format(second_engine),
        encoding="utf-8",
    )
    note("{} produced {}; verifying artifact.".format(second_engine, output_path.name))
    passed, _ = record_verification(
        state, output_path, second_engine, log_path=log_path, state_path=state_path
    )
    if not passed:
        raise RuntimeError("Demo artifact verification failed")
    note("Verified non-empty artifact; demo completed successfully.")

    report = [
        "# Quota Router local demo",
        "",
        "This demo is simulated locally and does not submit work to a real queue.",
        "",
    ]
    report.extend("- " + step for step in steps)
    report.extend([
        "",
        "Result: first-engine falsedone was detected; failover to fcc produced "
        "`demo-output.txt`; verification passed.",
        "",
    ])
    report_path.write_text("\n".join(report), encoding="utf-8")
    return output_path, report_path


def print_status(state):
    for engine in state["engines"]:
        health = engine.get("last_health_result") or {}
        print(
            "{name}: quota={quota}, tasks={tasks}, health={health}, checked={checked}".format(
                name=engine["name"],
                quota=engine.get("quota_state", "unknown"),
                tasks=",".join(engine.get("suitable_task_types", [])),
                health=health.get("result", "not checked"),
                checked=engine.get("last_health_timestamp") or "never",
            )
        )
    last = state.get("last_verification")
    print("last_verification={}".format(
        last.get("timestamp", "unknown") if last else "never"
    ))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Route tasks among free local AI engines.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Create the seeded engines.json state")
    commands.add_parser("status", help="Show engine quota and health state")
    health_parser = commands.add_parser("health", help="Check registered runners and recent queue evidence")
    health_parser.add_argument(
        "--probe", action="store_true",
        help="Reserved for a future explicit marker-task probe; default health is read-only",
    )
    route_parser = commands.add_parser("route", help="Copy a spec and queue a task")
    route_parser.add_argument("--type", required=True, choices=TASK_TYPES)
    route_parser.add_argument("--spec", required=True)
    route_parser.add_argument("--out", required=True, help="Expected artifact path")
    route_parser.add_argument("--dry-run", action="store_true")
    verify_parser = commands.add_parser("verify", help="Verify expected artifact exists and is non-empty")
    verify_parser.add_argument("--out", required=True)
    verify_parser.add_argument("--engine", choices=[e["name"] for e in ENGINE_SEEDS])
    commands.add_parser("demo", help="Run the local falsedone/failover demo")
    page_parser = commands.add_parser("page", help="Generate local status.html")
    page_parser.add_argument("--out", default=str(ROOT / "status.html"))
    args = parser.parse_args(argv)

    try:
        if args.command == "init":
            save_state(seed_state())
            print("Initialized {}".format(STATE_FILE))
            return 0
        state = load_state()
        if args.command == "status":
            print_status(state)
            return 0
        if args.command == "health":
            if args.probe:
                print("Probe submission is intentionally not implemented; health remains read-only.")
            for result in health_check(state):
                print(result)
            return 0
        if args.command == "route":
            result = route_task(
                state, args.spec, args.type, args.out, dry_run=args.dry_run
            )
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "verify":
            passed, result = record_verification(state, args.out, args.engine)
            print(json.dumps(result, indent=2))
            return 0 if passed else 1
        if args.command == "demo":
            output_path, report_path = run_demo(state)
            print("Demo verified: {}".format(output_path))
            print("Report: {}".format(report_path))
            return 0
        if args.command == "page":
            print("Generated {}".format(generate_page(state, args.out)))
            return 0
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print("quota-router: {}".format(exc), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
