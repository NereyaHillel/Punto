# Langfuse (tracing the chat)

Self-hosted, with Docker Compose, from a clone of Langfuse's repository: on your machine
for development, and on the Punto EC2 (a `t3.xlarge`, 100 GiB disk) at deploy. Langfuse
calls this setup fine for a single machine, without high availability or backups.

## 1. Clone it and create the secrets

Clone **outside** the Punto folder, then follow "Create the secrets" in
[Langfuse's Docker Compose guide](https://langfuse.com/self-hosting/deployment/docker-compose),
which writes a `.env` with random values inside the clone.

```bash
git clone https://github.com/langfuse/langfuse.git ~/langfuse
cd ~/langfuse
```

## 2. Move the ports that clash with Punto

Langfuse publishes **3000** (Punto's web app) and **5432** (Punto's Postgres). Add
`~/langfuse/docker-compose.override.yml` (`!override` replaces the list instead of
adding to it; it needs a recent Docker Compose, 2.24.4 or newer). Binding to
`127.0.0.1` keeps Langfuse, which holds riders' messages, off your network:

```yaml
services:
  langfuse-web:
    ports: !override
      - 127.0.0.1:3001:3000
    environment:
      NEXTAUTH_URL: http://localhost:3001
      AUTH_DISABLE_SIGNUP: ${AUTH_DISABLE_SIGNUP:-false}
  minio:
    ports: !override
      - 127.0.0.1:9090:9000
      - 127.0.0.1:9091:9001
  postgres:
    ports: !override
      - 127.0.0.1:5433:5432
  langfuse-ai-gateway:
    ports: !override
      - 127.0.0.1:3031:3031
```

```bash
docker compose up -d
```

On the EC2, only Punto's web port may be open in the security group. Reach Langfuse's
page through an SSH tunnel: `ssh -L 3001:localhost:3001 <ec2>`.

After you have created your account (next step), stop anyone else creating one: add
`AUTH_DISABLE_SIGNUP=true` to `~/langfuse/.env` and run `docker compose up -d` again.

## 3. Connect the chat

Open http://localhost:3001, create an account, an organisation and a project, then
create API keys under the project's settings. Put them in `services/assistant/.env`
(git ignores it; never commit or paste them):

```
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_BASE_URL=http://localhost:3001
```

Restart the assistant. Without both keys, tracing is off and nothing else changes.

## 4. Cost figures

Langfuse doesn't know the Bedrock model name. Under **Project Settings → Models**, add a
definition matching `eu.anthropic.claude-sonnet-5-5` with Bedrock's input and output
prices per token.

## What is recorded

One trace per chat turn (grouped by conversation): the rider's message, the replies, each
model call with its tokens, each transit tool call with its answer, and whether an
explanation passed the number check (`passed`, `retried`, `fallback`, `fixed`).
**Not recorded: the rider's coordinates.** Trip answers do keep the boarding stop and the
walking distance to it, so a rider's whereabouts can be roughly worked out from them.
