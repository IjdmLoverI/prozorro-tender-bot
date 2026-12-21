# Hosting the demo

The demo page is safe to put on the public internet. It needs no secret, makes no outgoing
request and accepts no input. The conversation is played once at start-up and kept as a
single HTML page in memory. It reads and writes no database that outlives the run, and the
only file it makes is a throwaway SQLite file in `/tmp` that is deleted before the page is
served. So there is no user data to store and nothing to reset.

## Run

```bash
docker compose up -d --build        # http://127.0.0.1:8080
```

Behind a reverse proxy (Caddy, nginx, Cloudflare Tunnel), point it at `127.0.0.1:8080` and
let the proxy do TLS. Do not publish the port on `0.0.0.0` without one.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_PORT` | `8080` | Host port that compose publishes (on 127.0.0.1 only) |
| `TENDERBOT_IMAGE` | `prozorro-tender-bot` | Name of the image compose builds |

Inside the container the command is `python -m tenderbot demo --serve --host 0.0.0.0
--port 8080`.

## Limits and checks

- Memory: the container is capped at 128 MB; it uses about 40 MB when idle.
- Rate and size: the server answers GET and HEAD only, with one fixed page of about 30 KB.
  A proxy rate limit is still a good idea for a public host.
- Health: `GET /healthz` returns `ok`. Compose runs `python -m tenderbot healthcheck`.
- Hardening: read-only root file system, no Linux capabilities, non-root user, a strict
  Content-Security-Policy with no scripts.

The real bot (profile `bot`) is not for public hosting: it needs a Telegram token and keeps
users' chat ids and filters in SQLite.
