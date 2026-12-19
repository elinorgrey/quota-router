#!/usr/bin/env python3
"""Quota Router agent for Agentverse / ASI:One (Agent Chat Protocol).

Hosted Agentverse: paste this whole file into a Hosted Agent editor and start
it. It needs no API key: routing, failover and artifact verification are
deterministic tool execution, not an LLM call.

Local run:  pip install -r requirements.txt && python agent.py
            (uses quota_router.py from this repository when available)

Try in ASI:One chat:
  Route a build task: write a landing page. copilot is zero, fcc is free.
  Route a build task and simulate falsedone: copilot free, fcc free.
  Route a research task: compare prices. copilot zero, fcc zero.
  status
"""

import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

try:  # Repository / local run: reuse the tested router implementation.
    import quota_router as _router
except Exception:  # Hosted single-file paste: use the embedded equivalent.
    _router = None

ENGINES = ("copilot", "fcc", "agy", "ember", "gemini")
DEFAULT_STATES = {
    "copilot": "free", "fcc": "free", "agy": "unknown",
    "ember": "unknown", "gemini": "unknown",
}
_STATE_WORDS = {
    "free": "free", "available": "free", "zero": "zero",
    "exhausted": "zero", "out": "zero", "unknown": "unknown",
}
HELP = (
    "I am Quota Router. I route a task to a free AI engine, fail over when an "
    "engine is out of quota or reports \"done\" without producing the artifact, "
    "and close the task only after the artifact exists and is non-empty.\n\n"
    "Try:\n"
    "- Route a build task: write a landing page. copilot is zero, fcc is free.\n"
    "- Route a build task and simulate falsedone: copilot free, fcc free.\n"
    "- Route a research task: compare prices. copilot zero, fcc zero.\n"
    "- status"
)


def parse_request(text):
    """Extract task type, engine quota states and falsedone simulation flag."""
    lowered = (text or "").lower()
    states = dict(DEFAULT_STATES)
    for name in ENGINES:
        match = re.search(
            r"\b" + name + r"\b\s*(?:is\s+|[:=]\s*)?(free|available|zero|exhausted|unknown)\b",
            lowered,
        )
        if match:
            states[name] = _STATE_WORDS[match.group(1)]
    task_type = "build"
    if "research" in lowered:
        task_type = "research"
    elif "simple" in lowered:
        task_type = "simple"
    falsedone = any(word in lowered for word in (
        "falsedone", "false done", "false-done", "without producing",
        "without an artifact", "simulate failure", "simulate a failure",
    ))
    return task_type, states, falsedone


def _status_text(states):
    lines = ["Engine quota state used for this request:"]
    lines += ["- {}: {}".format(name, states[name]) for name in ENGINES]
    free = [n for n in ENGINES if states[n] == "free"]
    lines.append("Eligible now: {}".format(", ".join(free) if free else "none"))
    return "\n".join(lines)


def _run_with_router(task_type, states, falsedone, task_text):
    """Execute the real quota_router tools inside a throwaway sandbox."""
    router = _router
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        queue, project = root / "queue", root / "project"
        log, state_path = project / "routing.log", project / "engines.json"
        state = router.seed_state()
        for engine in state["engines"]:
            engine["quota_state"] = states[engine["name"]]
            engine["working_dir"] = str(root / "work" / engine["name"])
            if states[engine["name"]] == "free":
                runner = queue / "run-{}-runner.py".format(engine["name"])
                runner.parent.mkdir(parents=True, exist_ok=True)
                runner.write_text("# runner marker\n", encoding="utf-8")
        spec = project / "spec.md"
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text(task_text.strip() + "\n", encoding="utf-8")
        artifact = root / "artifact.txt"

        result = router.route_task(
            state, spec, task_type, artifact, queue_root=queue,
            project_root=project, log_path=log, state_path=state_path,
        )
        if result["status"] == "waiting":
            return result, None, None, artifact

        first = result["engine"]
        if falsedone:
            passed, verification = router.record_verification(
                state, artifact, first, log_path=log, state_path=state_path,
                queue_root=queue, project_root=project,
            )
            failover = verification.get("failover") or {}
            if failover.get("status") != "queued":
                return result, verification, failover, artifact
            producer = failover["engine"]
        else:
            producer = first
        artifact.write_text(
            "Artifact produced by engine: {}\nTask type: {}\nTask: {}\n".format(
                producer, task_type, task_text.strip()[:500]),
            encoding="utf-8",
        )
        passed, verification = router.record_verification(
            state, artifact, producer, log_path=log, state_path=state_path,
            queue_root=queue, project_root=project,
        )
        return result, verification, {"engine": producer, "passed": passed}, artifact


def _run_embedded(task_type, states, falsedone, task_text):
    """Same rules as quota_router, for the hosted single-file deployment."""
    free = [n for n in ENGINES if states[n] == "free"]
    task_id = uuid4().hex[:12]
    if not free:
        recheck = (datetime.now().astimezone() + timedelta(minutes=15)).isoformat(timespec="minutes")
        return {"status": "waiting", "task_id": task_id, "recheck_at": recheck}, None, None, None
    result = {"status": "queued", "task_id": task_id, "engine": free[0],
              "candidates": free}
    if falsedone:
        verification = {"result": "falsedone", "engine": free[0]}
        if len(free) < 2:
            recheck = (datetime.now().astimezone() + timedelta(minutes=15)).isoformat(timespec="minutes")
            return result, verification, {"status": "waiting", "recheck_at": recheck}, None
        producer = free[1]
        verification["failover"] = {"status": "queued", "engine": producer}
    else:
        producer = free[0]
        verification = {"result": "verified", "engine": producer}
    with tempfile.TemporaryDirectory() as tmp:
        artifact = Path(tmp) / "artifact.txt"
        artifact.write_text(
            "Artifact produced by engine: {}\nTask type: {}\nTask: {}\n".format(
                producer, task_type, task_text.strip()[:500]), encoding="utf-8")
        passed = artifact.is_file() and artifact.stat().st_size > 0
    verification["result"] = "verified" if passed else "falsedone"
    return result, verification, {"engine": producer, "passed": passed}, None


def handle_request(text, use_router=True):
    """Pure entry point: one ASI:One message in, completed workflow out."""
    cleaned = (text or "").strip()
    if not cleaned or cleaned.lower() in ("help", "hi", "hello", "start"):
        return HELP
    task_type, states, falsedone = parse_request(cleaned)
    if cleaned.lower().startswith("status"):
        return _status_text(states) + "\n\n" + HELP

    if use_router and _router is not None:
        result, verification, outcome, _artifact = _run_with_router(
            task_type, states, falsedone, cleaned)
    else:
        result, verification, outcome, _artifact = _run_embedded(
            task_type, states, falsedone, cleaned)

    lines = [
        "Quota Router executed your {} task (id {}).".format(task_type, result["task_id"]),
        _status_text(states),
    ]
    if result["status"] == "waiting":
        lines.append(
            "⏳ Waiting: no free suitable engine. Nothing was faked as done. "
            "Recheck at {}.".format(result["recheck_at"]))
        return "\n".join(lines)

    lines.append("➡️ Routed to: {} (candidates: {}).".format(
        result["engine"], ", ".join(result.get("candidates", [result["engine"]]))))
    if falsedone:
        lines.append(
            "⚠️ {} reported \"done\" but produced no artifact — caught as falsedone.".format(
                result["engine"]))
        failover = (verification or {}).get("failover") or outcome or {}
        if failover.get("status") == "waiting" or not outcome or "engine" not in outcome:
            lines.append(
                "⏳ No other free engine to fail over to. Task stays waiting; "
                "recheck at {}.".format(failover.get("recheck_at", "soon")))
            return "\n".join(lines)
        lines.append("🔁 Failed over automatically to: {}.".format(outcome["engine"]))
    if outcome and outcome.get("passed"):
        lines.append(
            "✅ {} produced the artifact; verification passed (exists and non-empty). "
            "Task closed inside this chat.".format(outcome["engine"]))
    else:
        lines.append("❌ Verification did not pass; task was not closed.")
    return "\n".join(lines)


# --- Agent Chat Protocol layer (official fetch.ai / Agentverse pattern) ---
try:
    from uagents import Agent, Context, Protocol
    from uagents_core.contrib.protocols.chat import (
        ChatAcknowledgement,
        ChatMessage,
        EndSessionContent,
        TextContent,
        chat_protocol_spec,
    )

    def create_text_chat(text, end_session=False):
        content = [TextContent(type="text", text=text)]
        if end_session:
            content.append(EndSessionContent(type="end-session"))
        return ChatMessage(timestamp=datetime.utcnow(), msg_id=uuid4(), content=content)

    agent = Agent()
    protocol = Protocol(spec=chat_protocol_spec)

    @protocol.on_message(ChatMessage)
    async def handle_message(ctx: Context, sender: str, msg: ChatMessage):
        await ctx.send(
            sender,
            ChatAcknowledgement(timestamp=datetime.now(), acknowledged_msg_id=msg.msg_id),
        )
        text = msg.text()
        if not text:
            return
        try:
            response = handle_request(text)
        except Exception as exc:  # never leave the ASI:One user without a reply
            ctx.logger.exception("Quota Router failed")
            response = "Quota Router error: {}. Please retry, or type 'help'.".format(exc)
        await ctx.send(sender, create_text_chat(response))

    @protocol.on_message(ChatAcknowledgement)
    async def handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        pass

    agent.include(protocol, publish_manifest=True)

    if __name__ == "__main__":
        agent.run()
except ImportError:  # local tests without uagents installed
    agent = None
