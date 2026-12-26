# Deploying Punto

CloudFront gives riders HTTPS and keeps the map near them. Behind it, one AWS machine in `eu-north-1` runs everything: web on port 80, the assistant, transit, PostgreSQL and Langfuse ([deploy design](../docs/superpowers/specs/2026-12-12-deploy-design.md)).

| File | What it does |
|---|---|
| `aws.yml` | CloudFormation: the machine (`t3.xlarge`, 50 GiB), its fixed IP, the firewall (22 open; 80 and 3001 to CloudFront only), the two CloudFront addresses (the site, Langfuse), the Bedrock role and the SSH key. Every resource is tagged `Project=Punto` |
| `setup.sh` | Runs on first boot and can be run again by hand. It installs everything, creates the database and `.env` files, installs the services and the 05:30 timetable timer, and starts Langfuse |
| `systemd/` | `punto-transit`, `punto-assistant`, `punto-web`, `punto-timetable` (+ `.timer`), `punto-map` (+ `.timer`, monthly), `punto-osrm` (the walking-routes engine), `punto-walking` (+ `.timer`, monthly) and `punto-footpaths` |
| `map-refresh.sh` | Fetches Punto's own map into `MAP_DIR` (the monthly timer; `npm run map:fetch` for development) |
| `walking-refresh.sh` | Builds the walking-routes data (OpenStreetMap's Israel, OSRM's foot profile) into `/var/lib/punto/walking` and moves `punto-osrm` onto it (the monthly timer, on the 2nd) |
| `test-walking-refresh.sh` | Builds central Tel Aviv the same way and asks one route (by hand; Docker, a few minutes; `--save` re-records transit's OSRM test answers) |
| `check.sh` | The checks CI runs: shellcheck, cfn-lint, systemd, the workflows |
| `test-setup.sh` | Runs `setup.sh` twice in a fresh Ubuntu container (by hand; several minutes) |

The site is https://punto.oz-ai.click (the stack's `SiteUrl`; its `cloudfront.net` address works too); the machine's own address answers only SSH. CloudFront keeps built files, map tiles, fonts and icons, and passes everything else (pages, the chat, live data) straight to the machine. Between CloudFront and the machine it's plain HTTP.

## 1. Create the server (once)

```bash
aws cloudformation deploy --region eu-north-1 --stack-name punto \
  --template-file deploy/aws.yml --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides Branch=main --disable-rollback --tags Project=Punto
aws cloudformation describe-stacks --region eu-north-1 --stack-name punto \
  --query "Stacks[0].Outputs" --output table
```

- **First boot takes 15–25 minutes:** packages, the build, Langfuse and the first timetable load. The stack reaches `CREATE_COMPLETE` only when `setup.sh` signals success.
- **If it fails,** the stack shows the failed stage, and `--disable-rollback` keeps the machine up so you can read its log: `sudo tail -100 /var/log/punto-setup.log`.
- **Stuck at `CREATE_IN_PROGRESS` for the full 30 minutes, then a timeout:** first boot failed before `setup.sh` could report (apt or installing `cfn-signal`). Read the same log through Session Manager.
- **The first timetable load runs in the background** (about 3 minutes after the stack is ready). Until it lands, trips can't be planned. `journalctl -u punto-timetable` shows it.
- **Before this PR is merged,** use `Branch=feat/deploy`, because `setup.sh` exists only there.

## 2. GitHub Secrets (repository → Settings → Secrets and variables → Actions)

```bash
KEY_ID=$(aws cloudformation describe-stacks --region eu-north-1 --stack-name punto \
  --query "Stacks[0].Outputs[?OutputKey=='KeyPairId'].OutputValue" --output text)
aws ssm get-parameter --region eu-north-1 --with-decryption \
  --name "/ec2/keypair/$KEY_ID" --query Parameter.Value --output text > punto-key.pem
chmod 600 punto-key.pem
ssh-keyscan -t ed25519 <PublicIp>
```

| Secret | Value |
|---|---|
| `EC2_HOST` | the stack's `PublicIp` |
| `EC2_USER` | `ubuntu` |
| `EC2_SSH_KEY` | the whole content of `punto-key.pem` |
| `EC2_KNOWN_HOSTS` | the `ssh-keyscan` output line |

Then delete `punto-key.pem`, or keep it somewhere safe outside the repo. Until `EC2_HOST` is set, the deploy job skips with a notice.

## 3. On the machine (once)

SSH in (`ssh -i punto-key.pem ubuntu@<PublicIp>`), or use the AWS console's Session Manager.

1. **Nominatim contact:** in `/opt/punto/services/transit/.env`, set `NOMINATIM_USER_AGENT` to `Punto/0.1 (<your email>)` (Nominatim's usage policy). Then `sudo systemctl restart punto-transit`.
2. **Langfuse:**
   - Set its address first (the stack's `LangfuseUrl`), so logins work: `echo "NEXTAUTH_URL=<LangfuseUrl>" | sudo tee -a /opt/langfuse/.env`, then `cd /opt/langfuse && sudo docker compose up -d`.
   - Open `LangfuseUrl`. Its login page is **public** (the owner's choice): create your account right away, then turn sign-up off (below) before anyone else finds the page.
   - Create your account, an organisation and a project, then the project's API keys.
   - Put the keys in `/opt/punto/services/assistant/.env` (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`), then `sudo systemctl restart punto-assistant`.
   - Turn off sign-up: add `AUTH_DISABLE_SIGNUP=true` to `/opt/langfuse/.env`, then `cd /opt/langfuse && sudo docker compose up -d`.
   - Under Project Settings → Models, add `eu.anthropic.claude-haiku-5-5` with Bedrock's prices.

## 4. Check it

- `SiteUrl` opens the chat; the browser asks for your location on the first message, and a trip can be planned from there.
- The map is kept: `curl -sI <SiteUrl>/api/v1/map-files/sprites/light.png`, twice: the second says `x-cache: Hit from cloudfront`.
- `systemctl status punto-transit punto-assistant punto-web`
- `systemctl list-timers punto-timetable.timer` shows the next run at 05:30 Israel time.
- Logs: `journalctl -u punto-transit -n 100`; the map refresh: `journalctl -u punto-map -n 30`, next run: `systemctl list-timers punto-map.timer`
- Walking routes: `journalctl -u punto-walking -u punto-osrm -u punto-footpaths -n 50`; `curl -s 'http://127.0.0.1:5000/nearest/v1/foot/34.7818,32.0853'` on the machine answers `"code":"Ok"` once the engine is up. Until then (and whenever it's down) every walk is the straight-line estimate.

## Changing the stack

**Look before you apply.** Some changes replace the machine, and its database goes with it. Make a change set, and don't run it if `PuntoInstance` is in it with `Replacement: True` or `Conditional` (changing its security groups is one of those). A stack policy on the live stack also refuses to replace or delete `PuntoInstance`: such an update fails and rolls back. A new stack doesn't have it until you set it:

```bash
aws cloudformation set-stack-policy --region eu-north-1 --stack-name punto --stack-policy-body \
  '{"Statement":[{"Effect":"Deny","Action":["Update:Replace","Update:Delete"],"Principal":"*","Resource":"LogicalResourceId/PuntoInstance"},{"Effect":"Allow","Action":"Update:*","Principal":"*","Resource":"*"}]}'
```

The change set:

```bash
aws cloudformation deploy --region eu-north-1 --stack-name punto \
  --template-file deploy/aws.yml --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides UbuntuAmi=/aws/service/canonical/ubuntu/server/24.04/stable/20261211/amd64/hvm/ebs-gp3/ami-id \
  --no-execute-changeset
```

It prints the `describe-change-set` command; `aws cloudformation execute-change-set --region eu-north-1 --change-set-name <its ARN>` applies it. Leave out `Branch`: a new value changes the machine's first-boot script and restarts it.

## The site's name (once; done for punto.oz-ai.click)

The stack doesn't hold the name's certificate or DNS records: CloudFront needs the certificate in `us-east-1`, and other projects share the `oz-ai.click` zone.

1. Request a certificate for the name in ACM, region **us-east-1**, and add the CNAME it asks for to the zone. Leave that record there: renewals need it.
2. Change the stack (above) with `SiteDomain=<name>` and `SiteCertificateArn=<its ARN>` among the parameters. Later changes keep both values.
3. Point the name at CloudFront in Route 53: an A and an AAAA alias to the stack's `SiteCloudFrontName`.

## After merging the CloudFront PR (once)

1. Wait for the merge's deploy to finish, then change the stack as above. The old `http://<PublicIp>` address stops working as soon as it's applied; `SiteUrl` takes a few minutes to come up.
2. On the machine, replace `NEXTAUTH_URL` in `/opt/langfuse/.env` with `LangfuseUrl`, then `cd /opt/langfuse && sudo docker compose up -d`.
3. Langfuse's password travelled over plain HTTP until now: change it.

## After merging the map PR (once)

`sudo bash /opt/punto/deploy/setup.sh` on the machine: it installs the `pmtiles` tool, creates `/var/lib/punto/map`, and starts the first map download (about 190 MB, a few minutes, in the background). Until it lands, the maps show a plain background with the pins and lines on it. Check it with `journalctl -u punto-map -n 30`.

## After merging the walking-routes PR (once)

`sudo bash /opt/punto/deploy/setup.sh` on the machine: it creates `/var/lib/punto/walking`, enables `punto-osrm` and the walking timer, and starts the first build in the background (a ~100 MB download, then a few minutes of building). When it lands, `punto-osrm` starts on it and `punto-footpaths` writes the real walks between stops; transit picks them up within 10 minutes. Check it with `journalctl -u punto-walking -u punto-footpaths -n 50`.

## The ride history (once)

`.github/workflows/history.yml` downloads yesterday's history from Stride every night at 04:30 UTC and saves it to S3, whether or not the machine is on.

1. Change the stack (above): it adds the bucket and the workflow's role. The change set must not replace `PuntoInstance`.
2. In GitHub, Settings → Secrets and variables → Actions → **Variables**, set `HISTORY_BUCKET` (the stack's `HistoryBucketName`) and `HISTORY_ROLE_ARN` (`HistoryRoleArn`). Until both exist the workflow skips.
3. Fill the 30 days: Actions → Ride history → Run workflow, again and again until its log ends with `Went through every missing day` or `Nothing missing`. A day takes about 40 minutes, so all 30 take about 20 hours: 4 runs. Each run stops cleanly after 5 hours and the next goes on from there. Or run it on a laptop with AWS access to the bucket, but never both at once:

```bash
cd services/transit
HISTORY_BUCKET=<HistoryBucketName> uv run python -m transit.download_history
```

**On the server**, `punto-history.timer` imports the new days into Postgres at every boot and every 30 minutes, and each deploy does it before the restart. The deploy also writes `HISTORY_BUCKET` into transit's `.env`. `journalctl -u punto-history -n 50` shows each day and how many are here.

- **A deploy that stops at "Ride history"**: the old version is still running. The log says why: S3 didn't answer or a file is broken (run the deploy again), or the disk has under 8 GB free (`df -h /`; make room first, or set `HISTORY_MIN_FREE_GB`).
- **An urgent fix can't wait for that**: put an empty `HISTORY_BUCKET=` in transit's `.env` and run the deploy again. The import is then skipped, and no new days come in until you put the name back.
- **After a stopped deploy, don't restart the server before the next good deploy**: a restart starts the new version with whatever days it has.
- **A newly built server** has no `HISTORY_BUCKET` until its first deploy.
- **Cards say there are no figures**: fewer than 7 days are imported.

A failed night is made up by the next one. Which days are there: `aws s3 ls s3://<HistoryBucketName>/days/v1/` (a day counts once its `.json` is there). GitHub stops scheduled workflows after 60 days without activity in a public repository; it emails first.

## Every merge to main

`.github/workflows/deploy.yml` connects over SSH. It pulls, runs `uv sync`, migrates the database, imports the ride history's new days, builds web, restarts the three services, and checks each `/health` (waiting up to 2 minutes for transit's warm-up). Any failure fails the job.

## Re-running setup by hand

`sudo bash /opt/punto/deploy/setup.sh`. It never overwrites the database password, the `.env` files or Langfuse's secrets.

## Deleting everything

```bash
aws cloudformation delete-stack --region eu-north-1 --stack-name punto
```

This deletes the machine and its disk (the database and Langfuse's data with it), the IP, the roles and the key. The history bucket stays: empty and delete it by hand.
