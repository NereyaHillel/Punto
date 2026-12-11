# Agent evals

Scripted conversations run against the **real model** through the real chat graph. Not
in CI: they cost money and need AWS credentials. Run them before a release and after
changing a prompt (`SYSTEM`, `SYSTEM_EXPLAIN`, `SYSTEM_PLACES`) or the model.

```bash
cd services/assistant
uv run python -m evals.run                       # all cases
uv run python -m evals.run why_orange_hebrew     # one
uv run python -m evals.run --model eu.anthropic.claude-haiku-5-5
```

`transit.json` is real `find_place` and `plan_trip` output recorded on 2026-12-08, with
**hand-set** arrivals and reliability (orange, GPS 12 minutes old, on time 62%) so the
explanations are always about the same thing. The `find_place` answers for "ברקת",
"שוהם" and "צ'ק פוינט תל אביב" (towns first) were recorded on 2026-12-11 for the
place-choice cases.
