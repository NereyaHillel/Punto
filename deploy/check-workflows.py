"""The deploy workflow deploys every merge to main, skips until the server is set up,
imports the ride history before the restart, waits for transit's warm-up, and checks web on
its public port; CI runs the deploy checks. The history workflow runs nightly on main with
AWS access that outlasts it."""

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load(name: str) -> dict:
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text("utf-8"))


def main() -> int:
    problems = []
    deploy = load("deploy.yml")
    on = deploy.get(True) or deploy.get("on")  # YAML 1.1 reads the key `on` as True
    if on.get("push", {}).get("branches") != ["main"]:
        problems.append("deploy.yml must run on push to main")
    steps = deploy["jobs"]["deploy"]["steps"]
    gate = next((s for s in steps if s.get("id") == "gate"), None)
    if gate is None or "EC2_HOST" not in str(gate.get("env", {})):
        problems.append("deploy.yml needs a first step `gate` that reads EC2_HOST from env")
    else:
        after = steps[steps.index(gate) + 1 :]
        for step in after:
            if step.get("if") != "steps.gate.outputs.configured == 'true'" and not (
                "always()" in str(step.get("if", "")) and "configured" in str(step.get("if", ""))
            ):
                problems.append(f"deploy.yml step {step.get('name')!r} runs even when not set up")
    script = "\n".join(str(s.get("run", "")) for s in steps)
    if '"web 80"' not in script or "--retry 40" not in script:
        problems.append("deploy.yml health checks: web on 80, up to 2 minutes (--retry 40)")
    if 'export PATH="$HOME/.local/bin:$PATH"' not in script:
        problems.append("deploy.yml: over SSH uv isn't on PATH; export ~/.local/bin first")
    template = (ROOT / "deploy" / "aws.yml").read_text("utf-8")
    if "cloudformation:SignalResource" not in template:
        problems.append("aws.yml: the instance role must be allowed to signal its stack")
    if "CPUCredits: standard" not in template:
        problems.append("aws.yml: t3 CPU credits must be standard (no surprise bills)")
    setup = (ROOT / "deploy" / "setup.sh").read_text("utf-8")
    if "start --no-block punto-timetable.service" not in setup:
        problems.append("setup.sh: the first timetable load must not block or fail the boot")
    readme = (ROOT / "deploy" / "README.md").read_text("utf-8")
    if "CREATE_IN_PROGRESS" not in readme:
        problems.append("README: say what a stack stuck at CREATE_IN_PROGRESS means")
    if "install -m 644 deploy/systemd/punto-" not in script or "daemon-reload" not in script:
        problems.append("deploy.yml must install the systemd units and run daemon-reload")
    for unit in ("punto-map.timer", "punto-walking.timer", "punto-history.timer", "punto-osrm"):
        if unit not in script:
            problems.append(f"deploy.yml must enable {unit}")
    order = [
        script.find(step)
        for step in ("transit.migrate", "transit.import_history", "restart punto-transit")
    ]
    if -1 in order or order != sorted(order):
        problems.append("deploy.yml: migrate, then import the ride history, then restart")
    if deploy["jobs"]["deploy"].get("timeout-minutes") != 60:
        problems.append("deploy.yml: 60 minutes, for the first import of the ride history")
    history = load("history.yml")
    on = history.get(True) or history.get("on")
    job = history["jobs"]["download"]
    if not on.get("schedule") or "workflow_dispatch" not in on:
        problems.append("history.yml must run nightly, and by hand")
    if history.get("concurrency", {}).get("cancel-in-progress") is not False:
        problems.append("history.yml: one run at a time, never cancelled half-way")
    if job.get("if") != "github.ref == 'refs/heads/main'":
        problems.append("history.yml must run on main only (the AWS role trusts nothing else)")
    if "21600" not in str(job["steps"]) or "MaxSessionDuration: 21600" not in template:
        problems.append("history.yml and aws.yml: AWS access must outlast the 5-hour download")
    pr = load("pr.yml")
    if "bash deploy/check.sh" not in str(pr):
        problems.append("pr.yml must run bash deploy/check.sh")
    for p in problems:
        print(f"workflow check: {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
