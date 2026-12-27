# Agent evals

Scripted conversations run against the **real model** through the real chat graph. Not
in CI: they cost money and need AWS credentials. Run them before a release and after
changing the prompt (`SYSTEM` in `model.py`), a tool's description or the model.

```bash
cd services/assistant
uv run python -m evals.run                       # all cases
uv run python -m evals.run why_orange_hebrew     # one
uv run python -m evals.run --model eu.anthropic.claude-opus-5-5   # another model
```

`transit.json` is real `find_place` and planner output recorded on 2026-12-08, with
**hand-set** arrivals and reliability (orange, GPS 12 minutes old, on time 62%) so the
explanations are always about the same thing. The `find_place` answers for "ברקת",
"שוהם" and "צ'ק פוינט תל אביב" (towns first) were recorded on 2026-12-11 for the
place-choice cases. Those for "כיכר המדינה" and "תחנה מרכזית תל אביב" were recorded on 2026-12-27.
