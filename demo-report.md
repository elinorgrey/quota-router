# Quota Router local demo

This demo is simulated locally and does not submit work to the queue folder (`QUOTA_ROUTER_QUEUE_ROOT`, default `./queue`).

- 2026-12-12T20:23:59+02:00 Started local-only simulation; no real queue task submitted.
- 2026-12-12T20:23:59+02:00 Attempt 1 selected copilot (free build engine).
- 2026-12-12T20:23:59+02:00 copilot reported done but produced no artifact; verifying.
- 2026-12-12T20:23:59+02:00 Falsedone caught for copilot; task failed over to fcc.
- 2026-12-12T20:23:59+02:00 fcc produced demo-output.txt; verifying artifact.
- 2026-12-12T20:23:59+02:00 Verified non-empty artifact; demo completed successfully.

Result: first-engine falsedone was detected; failover to fcc produced `demo-output.txt`; verification passed.
