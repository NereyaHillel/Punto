# Deploy to EC2 (workflow step 14, PR 1 of 2): design

Branch `feat/deploy`. PR 2 of this step, the self-hosted map tiles drawn with MapLibre GL JS, is designed separately.

## Why

Punto runs only on the developer's machine. This step puts it on one AWS machine that riders can open in a browser, and makes every merge to `main` deploy it. A broken service fails the deploy job loudly, instead of silently serving a half-broken app.

## What the user decided

- **No HTTPS for now: plain HTTP on the machine's fixed IP,** as spec §7 says. Browsers give no location to a plain-HTTP page, so on the live site the chat asks "מאיפה יוצאים?" and "plan again from here" keeps the confirmed origin. These are the spec's existing edge cases; nothing new to build.
  - **Later, as its own change:** CloudFront in front, for a free `https://….cloudfront.net` address (the chat's streamed route uncached). Nothing in this step may make that harder.
- **AWS resources come from a CloudFormation template in the repo** (`deploy/aws.yml`). Claude deploys it, after showing the user exactly what it creates and getting a yes, because it costs money.
- **The machine is set up by one re-runnable script in the repo** (`deploy/setup.sh`), run on first boot. After that, deploys go through the existing `.github/workflows/deploy.yml`, over SSH.
- **Two PRs:** this one is the deploy; the map switch is the next PR.
- **No rate limit and no budget alert for now.** The chat is open to anyone, and every message calls the paid model. The user accepts that risk until there are real users. The machine's own cost is roughly $130–150 a month, before Bedrock.

## Approaches

**How AWS resources are made:**
- **CloudFormation template, deployed by Claude with the user's approval (chosen).** Reviewable, repeatable and deletable in one go, and everything is tagged.
- A console checklist the user follows: easy to miss a setting, and hard to reproduce.

**How the machine is configured:**
- **One idempotent bash script, run by UserData on first boot (chosen).** Readable, lives in the repo, and can be re-run by hand.
- Ansible: a new tool and language for one machine.
- A baked machine image (AMI, Packer): a new image for every change. Overkill.

## Constraints

- **The AWS account is shared** with other people's projects (AgroPilot, alonit-rag, aeroproof).
  - Every resource is named `punto-…` and tagged `Project=Punto`.
  - The template creates only new resources. It never touches, imports or reuses anything existing.
- **Region `eu-north-1`** (Stockholm), the assistant's default `AWS_REGION`. The model is `eu.anthropic.claude-sonnet-5-5`, a cross-region inference profile.
- **Size:** `t3.xlarge` with a 50 GiB gp3 disk. Spec §7 first said 100 GiB, but the account's `students/LimitEC2` policy denies disks over 50 GiB (found when the first stack failed); 50 GiB is enough for the OS, PostgreSQL, Langfuse and the builds. Ubuntu 24.04 LTS, using the latest AMI from AWS's public SSM parameter.
- **Secrets never go in git.**
  - The DB password and Langfuse's secrets are generated on the machine.
  - The model uses the instance role (no key).
  - The SSH deploy key goes in GitHub Secrets.
- **Only these ports are open:** web's (80), Langfuse's web (3001) and SSH (22, key-only, password login off). transit (8001), assistant (8002), Postgres (5432) and Langfuse's other ports (5433, …) listen on 127.0.0.1 only.
- **Langfuse is public, by the user's later choice (2026-12-12),** after the risks were laid out: plain HTTP (its password and session cookie travel readable), it holds riders' messages and boarding stops, and the login page is reachable by bots. Sign-up is turned off right after the first account; HTTPS comes with the CloudFront step.
- **The repo is public,** so the machine clones `https://github.com/NereyaHillel/Punto` without a key.

## Design

### `deploy/aws.yml` (CloudFormation)

**Parameters:**
- `InstanceType`: default `t3.xlarge`.
- `Branch`: default `main`. The first stack is created with `Branch=feat/deploy`, because `setup.sh` and the units exist only there before the PR merges. The first deploy after the merge then checks out `main` (`deploy.yml` does `git checkout --detach <sha>`).

**Resources:**
- **`punto-sg`**, a security group in the default VPC:
  - in: tcp 80 and tcp 22 from 0.0.0.0/0 and ::/0. GitHub Actions deploys over SSH from changing addresses, so 22 can't be narrowed; login is key-only;
  - out: everything.
- **`punto-ec2-role` and an instance profile:**
  - `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream` on `arn:aws:bedrock:*:*:inference-profile/eu.anthropic.*` and `arn:aws:bedrock:*::foundation-model/anthropic.*`;
  - plus `AmazonSSMManagedInstanceCore`, so the machine can be reached through AWS Session Manager even without SSH.
- **`punto-key`**, an `AWS::EC2::KeyPair` (ed25519). AWS keeps its private key in SSM Parameter Store at `/ec2/keypair/<id>`. The user copies it into the GitHub secret `EC2_SSH_KEY`, using a command in `deploy/README.md`.
- **`punto`, the instance itself:**
  - the AMI from `{{resolve:ssm:/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id}}`;
  - a 50 GiB gp3 root disk, deleted with the instance;
  - IMDSv2 required;
  - UserData that clones the repo to `/opt/punto` (branch `Branch`) and runs `deploy/setup.sh` as root, logging to `/var/log/punto-setup.log`.
  - **A `CreationPolicy` (30-minute timeout):** `setup.sh` ends with `cfn-signal` (success, or failure with the failed stage), so a broken setup fails the stack instead of leaving a `CREATE_COMPLETE` machine that doesn't work. The runbook deploys with `--disable-rollback`, so a failed machine stays up to read its log.
- **`punto-eip`,** an Elastic IP associated with the instance.

**Outputs:** the public IP, the instance id, the key pair id, and the SSH command.

### `deploy/setup.sh` (idempotent; run as root; safe to re-run)

1. **System packages (apt):** PostgreSQL 16, git, curl, build-essential, and Docker Engine with the compose plugin (Docker's apt repository).
2. **Tools:**
   - Node 24 from NodeSource, the version CI uses;
   - uv, installed for the `ubuntu` user. It downloads Python 3.14 itself on `uv sync`.
3. **App directory:** `/opt/punto`, owned by `ubuntu`. Every service runs as `ubuntu`, which is also the SSH deploy user (`EC2_USER=ubuntu`), so `git pull`, `uv sync` and `npm run build` need no ownership changes.
4. **Database:**
   - a role `punto` with a random password generated once and kept in `/opt/punto/services/transit/.env` (mode 600);
   - a database `punto`, `ENCODING 'UTF8' LC_COLLATE 'C.UTF-8' LC_CTYPE 'C.UTF-8' TEMPLATE template0`, owned by `punto` (so it can create `pg_trgm`);
   - it already exists on a re-run, and nothing is overwritten.
5. **`.env` files,** written only if missing; a re-run never overwrites a value:
   - `services/transit/.env`: `DATABASE_URL`, and `NOMINATIM_USER_AGENT` left as a placeholder the user must fill in (the README says so);
   - `services/assistant/.env`: `AWS_REGION=eu-north-1`, `LANGFUSE_BASE_URL=http://127.0.0.1:3001`, and the two Langfuse keys empty, so tracing is off until filled;
   - `services/web/.env.local`: nothing beyond the defaults (`TRANSIT_URL` and `ASSISTANT_URL` already point at 127.0.0.1).
6. **Build once:** `uv sync --locked --no-dev` in each Python service, `python -m transit.migrate`, then `npm ci && npm run build` in web.
7. **Systemd units,** from `deploy/systemd/` and copied to `/etc/systemd/system/`:
   - `punto-transit.service`: `uv run --no-sync transit`;
   - `punto-assistant.service`: `uv run --no-sync assistant`;
   - `punto-web.service`: `npx next start -p 80 -H 0.0.0.0`, with `AmbientCapabilities=CAP_NET_BIND_SERVICE`;
   - all three: `User=ubuntu`, `Restart=on-failure`, `EnvironmentFile` where needed, the right `WorkingDirectory`, and `After=postgresql.service` for transit;
   - **`punto-timetable.service` + `.timer`:** `python -m transit.load_timetable` at **05:30 Asia/Jerusalem** every day (`OnCalendar=*-*-* 05:30:00 Asia/Jerusalem`, `Persistent=true`).
8. **sudo:** `/etc/sudoers.d/punto` lets `ubuntu` run `systemctl restart punto-*` without a password. `ubuntu` already has full sudo on Ubuntu's AMI; the file just makes the deploy job's need explicit.
9. **SSH:** `PasswordAuthentication no` in `/etc/ssh/sshd_config.d/punto.conf`.
10. **Langfuse** (docs/langfuse.md, the machine variant):
    - clone into `/opt/langfuse`, **checked out at a pinned release tag** written in `setup.sh` (the latest v3 release when this is built), so a re-run never pulls a breaking release;
    - generate its `.env` secrets once;
    - write the `docker-compose.override.yml` from docs/langfuse.md (every port on 127.0.0.1; web 3001, Postgres 5433), with `AUTH_DISABLE_SIGNUP=true` after the first account;
    - `docker compose up -d`, with `restart: unless-stopped` so it survives a reboot.
11. **First timetable load:** run `punto-timetable.service` once (about 3 minutes), then enable and start everything.

The script logs each numbered stage and exits non-zero on the first failure.

### `deploy.yml` changes

- Run on `push` to `main`, as well as by hand.
- **Skip with a notice when the `EC2_HOST` secret isn't set,** so merges before the stack exists don't show a red job.
- Health checks: transit 8001, assistant 8002, **web 80**. They retry for up to about 2 minutes, because transit's journey planner needs about 70 s to load the timetable after a restart.
- The rest stays as it is: pull, `uv sync`, migrate, `npm ci && npm run build`, restart, and logs on a failed health check.

### `deploy/README.md` (the runbook)

1. **Deploy the stack:** the `aws cloudformation deploy` command.
2. **Fetch the private key** (`aws ssm get-parameter --with-decryption`) and set the GitHub Secrets: `EC2_HOST` (the IP), `EC2_USER=ubuntu`, `EC2_SSH_KEY`, `EC2_KNOWN_HOSTS` (from `ssh-keyscan -t ed25519`).
3. **Fill in `NOMINATIM_USER_AGENT`** with a contact address, then restart transit.
4. **Langfuse:**
   - open it through an SSH tunnel (`ssh -L 3001:127.0.0.1:3001`);
   - create the first account, then turn sign-up off;
   - create a project and its keys, and put them in the assistant's `.env`;
   - add the model's price; then restart the assistant.
5. **Check:** `http://<IP>/` loads, a chat turn works, and `systemctl status punto-*` and `journalctl -u punto-…` look right.
6. **Delete everything:** `aws cloudformation delete-stack` (this also releases the Elastic IP).

### Spec and workflow

- **Spec §7:**
  - the diagram gains the timetable timer and Langfuse;
  - the table mentions the CloudFormation template, the setup script, the instance role, port 80, and SSH key-only;
  - a line says HTTPS comes later through CloudFront.
- **Workflow step 14:** marked PR 1 (deploy) and PR 2 (tiles).

## Tests and checks

- **CI checks the scripts:**
  - `shellcheck deploy/*.sh`;
  - `cfn-lint deploy/aws.yml`;
  - `systemd-analyze verify` on the units, in a container step if available, otherwise skipped.
- **A dry run of `setup.sh`** in an Ubuntu 24.04 container, where possible without systemd: a check that a second run changes nothing (the DB already exists, the `.env` files are kept).
- **The real check is the deploy itself** (spec §8): after the stack is up and the secrets are set, the user merges to `main`, `deploy.yml` runs, and every `/health` passes. A deliberately broken service makes the job fail.

## Checked before writing (eu-north-1, read-only)

- **The account has room:**
  - a default VPC exists;
  - Elastic IPs: 6 used of a quota of 20;
  - standard vCPU quota: 264.
- **The model is available:** the inference profile `eu.anthropic.claude-sonnet-5-5` is there.
- **The nightly timetable needs no restart:** the journey store (`journeys/store.py`) checks `gtfs.feed.loaded_at` every `journey_reload_check_minutes` and rebuilds in the background. The timer runs the load only.
- **Memory fits:** a `t3.xlarge` has 16 GiB. Langfuse needs about 4–6 GiB (ClickHouse, Redis, MinIO, its Postgres), plus Punto's Postgres, transit (journey arrays about 110 MB plus the Python process), the assistant and Next.js.
- **The repo is public:** `https://github.com/NereyaHillel/Punto` answers 200 without a login.

## Left to the builder

- Exact apt package names and the Docker and NodeSource repository setup.
- How CI runs shellcheck and cfn-lint (an existing job, or a new `deploy` job in `pr.yml`).
- The wording of the README.

## My calls (not discussed)

- Web listens on port 80 directly (with a capability), with no reverse proxy. CloudFront can later use port 80 as its origin.
- Everything runs as the `ubuntu` user.
- The SSH key is created by CloudFormation and stored in SSM. SSM Session Manager stays available as a back door.
- Port 22 is open to everyone, key-only and password login off, because GitHub's runners use changing addresses. Closing it would mean deploying through SSM with GitHub OIDC instead (a possible later change).
- The deploy job's health checks wait up to about 2 minutes, for transit's timetable warm-up.
- `NOMINATIM_USER_AGENT` is filled in by hand on the machine; this design doesn't put a contact address anywhere in the repo.
- The stack is first created from `feat/deploy`; it fails loudly (cfn-signal) if setup breaks, and stays up for debugging.
- Langfuse is pinned to a release tag.
- The deploy job skips with a notice until the `EC2_HOST` secret exists.
