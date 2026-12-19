# Quota Router

Quota Router is a local, Python-stdlib-only prototype for routing build, research, and simple tasks to suitable free AI engines. It records local quota/health state, copies task specs into the chosen engine's working directory, writes queue task files, verifies artifacts, and provides a static local status page. It never uses paid quota.


## ASI:One / Agentverse agent (Merry Shipmas)

`agent.py` is a thin Agent Chat Protocol (ACP) layer over the router, built on
the official fetch.ai pattern (`Protocol(spec=chat_protocol_spec)`,
`ChatMessage`/`ChatAcknowledgement`, `agent.include(protocol, publish_manifest=True)`).
It needs no API key: routing, failover and artifact verification are
deterministic tool execution inside the chat, not an LLM call.

Deploy on Agentverse: create a Hosted Agent, paste the whole `agent.py`, set
the profile name/description/keywords below, start it, then use
"Chat with Agent" or find it through ASI:One with the Agents toggle on.

- Name: Quota Router
- Handle: @quota-router
- Agentverse profile: https://agentverse.ai/agents/details/agent1qd8a52r6dy3yn4uuvytx8n62rjkx4yxrvkve99tzzv00ye4cahvjjqelvhl/profile
- Agent address: agent1qd8a52r6dy3yn4uuvytx8n62rjkx4yxrvkve99tzzv00ye4cahvjjqelvhl
- Description: Routes build/research tasks to a free AI engine, fails over
  when an engine is out of quota or reports "done" without producing the
  artifact, and closes a task only after the artifact exists and is non-empty.
- Keywords: quota, routing, failover, task orchestration, verification, AI engines

Try in ASI:One chat:

```text
Route a build task: write a landing page. copilot is zero, fcc is free.
Route a build task and simulate falsedone: copilot free, fcc free.
Route a research task: compare prices. copilot zero, fcc zero, agy zero, ember zero, gemini zero.
status
```

Run locally instead: `pip install -r requirements.txt && python agent.py`
(locally it reuses `quota_router.py`; hosted as a single file it uses the
embedded equivalent of the same rules). Tests need no dependencies:
`python -m unittest test_quota_router test_agent -v` (16 tests).

## Requirements and commands

Python 3 is required; there are no pip dependencies. From this folder:

```powershell
python quota_router.py init
python quota_router.py health
python quota_router.py status
python quota_router.py route --type build --spec .\my-spec.md --out .\artifact.txt
python quota_router.py route --type research --spec .\research.md --out .\findings.md --dry-run
python quota_router.py verify --out .\artifact.txt --engine copilot
python quota_router.py demo
python quota_router.py page
python -m unittest test_quota_router test_agent -v
```

`init` creates `engines.json` with the supplied seed. `health` is read-only by default: it finds engine-specific runner scripts under the queue folder (`QUOTA_ROUTER_QUEUE_ROOT`, default `./queue`) by filename and checks for recent, engine-tagged evidence in its done/failed folders. It records result and timestamp both in `engines.json` and `routing.log`. A runner is never executed by health. `--probe` is intentionally not implemented, to avoid unexpectedly putting work in the live queue.

`route` always copies the source spec into the engine's configured `working_dir`; queued task headers include `engine`, `code_only: true`, `decomp: complete`, `research_ref`, and `working_dir`. A normal route writes a task under `<queue>/inbox`. `--dry-run` writes it under this project folder's `dry-run` directory instead. It routes only when the engine is free and a matching queue runner is discoverable. With no eligible engine, it logs a waiting task and recheck time, returning normally.

`verify` succeeds only when the expected artifact exists and has non-empty content. A claimed completion without one is recorded as `falsedone` in state and the routing log; when that task was routed by this CLI, verification automatically queues it on the next eligible engine, or leaves it waiting with a recheck time. `demo` simulates that falsedone on Copilot, failover to fcc, then artifact production and verification entirely in this project folder; it does not submit to the real queue. `page` generates `status.html` from the state, queue-folder counts when readable, and the recent routing log. Engine quota counts are optional `used_today` and `remaining_today` values in `engines.json`; missing values are shown as unknown rather than inferred from task counts. Queue counts cover immediate entries in the inbox/running/done/failed folders, and are unknown when the queue root is unavailable.

## Architecture

`quota_router.py` is the CLI and contains the JSON state, queue discovery, routing, verification, demo, and HTML rendering helpers. `engines.json` is the local source of truth; `routing.log` is an append-only event trail. `test_quota_router.py` exercises failover selection, falsedone rejection, waiting when no engine is free, copied specs, and logging. The status page is self-contained with mobile-first CSS, collapsible topic tabs, and a persisted system/light/dark theme selector.

The hackathon pitch: **Quota Router keeps local AI-assisted building moving when one free engine runs out of quota. It selects a suitable available free runner, carries the specification into its working folder, and treats a task as complete only after the requested artifact is actually present and non-empty. A local status page makes engine health, quota, routing decisions, and verification visible without paid services or external dependencies.**

## Known limits

- Queue runner and working-directory names vary by installation. Runner discovery is filename-based; edit `working_dir` in `engines.json` if the installation uses different task workspaces. The seeded work directories are defaults, not claims that those runners/folders were found.
- `route` writes a task but does not execute runner scripts or monitor the queue asynchronously. Call `verify` after a runner reports completion; a missing artifact automatically fails over a tracked task.
- Health uses recent engine-tagged evidence; no evidence or no runner is reported honestly and does not consume quota. Health does not prove remote model availability.
- No live task was submitted by `demo`. The prototype does not interact with visible screens, send messages, alter subscriptions, or publish anything.

## Python launcher

If `python` is not on PATH but the Python launcher is installed, use the same commands with `py -3`, for example `py -3 quota_router.py health` and `py -3 -m unittest test_quota_router -v`.


