---
title: "Troubleshooting a Dead ntfy Container & Fixing a Caddy TLS Handshake Error"
date: "2026-12-13"
category: "Runbook"
summary: "Diagnosing why a self-hosted push notification container stayed stuck in Exited (127) for six months, migrating it to persistent Docker Compose with deny-all auth, and resolving an SSL_ERROR_INTERNAL_ERROR_ALERT caused by a Caddyfile paste bug."
stack: "Ubuntu 24.04 · Docker Compose v5 · ntfy v2.38.4 · Caddy 2.6 · Porkbun DDNS"
takeaway: "Always inspect container mount paths after unexpected exit codes, validate reverse-proxy configs before reloading, and verify deny-all auth explicitly with an unauthenticated curl test."
tags: [Docker, Reverse-Proxy, TLS, Security, Troubleshooting]
---

## Problem / Goal

To support automated homelab alerting, I needed a reliable, self-hosted push notification endpoint reachable from my phone over HTTPS (`https://ntfy.homelab.example.com`) without exposing anonymous write access to the public internet.

Checking the mini PC (`192.168.0.114`) over SSH showed an existing `ntfy` container had been sitting in **`Exited (127)`** for six months.

---

## Step 1 — Root-Cause Diagnosis (`docker inspect`)

Before deleting or recreating anything, I inspected the stopped container's exit state and volume mounts:

```bash
docker ps -a --format "table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"
docker inspect big-bear-ntfy-app-1 --format "Mounts={{json .Mounts}} State={{json .State}}"
```

The container's error field pointed straight to the root cause:

```text
failed to fulfil mount request: open /tmp/casaos-compose-app-2799810118/ntfysh_config: no such file or directory
```

When the app was originally installed via a dashboard wrapper, its relative volume paths resolved into `/tmp/`. The moment the server rebooted, Linux cleared `/tmp`, leaving Docker unable to mount the directories on startup.

---

## Step 2 — Rebuilding with Persistent Volumes & `deny-all` Auth

Instead of patching an ephemeral path, I removed the broken container and created a clean, persistent Docker Compose stack in `~/docker/ntfy/` with three explicit host directories (`config/`, `cache/`, `lib/`).

Because the service would be reachable over public HTTPS, locking down default access was mandatory before exposing it:

```yaml
# ~/docker/ntfy/config/server.yml
base-url: "https://ntfy.homelab.example.com"
listen-http: ":80"
behind-proxy: true

cache-file: "/var/cache/ntfy/cache.db"
cache-duration: "72h"
attachment-cache-dir: "/var/cache/ntfy/attachments"

auth-file: "/var/lib/ntfy/user.db"
auth-default-access: "deny-all"
enable-login: true
enable-signup: false
```

```yaml
# ~/docker/ntfy/docker-compose.yml
services:
  ntfy:
    image: binwiederhier/ntfy:latest
    container_name: ntfy
    command: ["serve"]
    environment:
      - TZ=America/New_York
    volumes:
      - ./config:/etc/ntfy
      - ./cache:/var/cache/ntfy
      - ./lib:/var/lib/ntfy
    ports:
      - "7200:80"
    healthcheck:
      test: ["CMD-SHELL", "wget -q --tries=1 http://localhost:80/v1/health -O - | grep -q healthy || exit 1"]
      interval: 60s
      timeout: 10s
      retries: 3
    restart: unless-stopped
```

After `docker compose up -d`, I created two accounts following least privilege:
- A personal `admin` login for the mobile app and web UI.
- A dedicated automation service user (`hermes`) restricted to `homelab-*` topics, authenticated with a bearer token stored strictly in a `chmod 600` `.env` file on the workstation.

```bash
docker exec ntfy ntfy user add --role=user hermes
docker exec ntfy ntfy access hermes "homelab-*" rw
docker exec ntfy ntfy token add --label "workstation-alerts" hermes
```

---

## Step 3 — DNS, Caddy HTTPS & Troubleshooting `SSL_ERROR_INTERNAL_ERROR_ALERT`

After adding `ntfy` to the `SUBDOMAINS` list in `porkbun-ddns` and adding a Caddy reverse-proxy block, browsing to `https://ntfy.homelab.example.com` immediately failed with **`SSL_ERROR_INTERNAL_ERROR_ALERT`**.

Instead of guessing whether DNS or Let's Encrypt was broken, I checked both layers in order:

```bash
# 1. Verify public DNS resolution
dig +short ntfy.homelab.example.com @1.1.1.1
# -> 203.0.113.10 (matched other working subdomains)

# 2. Inspect the tail of /etc/caddy/Caddyfile
nl -ba /etc/caddy/Caddyfile | tail -n 20
```

DNS was already propagated—the real culprit was in `/etc/caddy/Caddyfile`. When pasting a `<< "EOF"` heredoc command in the terminal, leading spaces indented the closing `EOF` terminator, causing `tee` to append literal shell lines to the bottom of the Caddyfile so Caddy refused to reload or request a TLS certificate.

> [!TIP] Safe Config Staging Pattern
> Stage reverse-proxy edits into a temporary file, run `caddy validate` on the staged copy, and only overwrite the live config once validation exits `0`.

```caddyfile
ntfy.homelab.example.com {
	reverse_proxy 127.0.0.1:7200 {
		flush_interval -1
	}
}
```

```bash
caddy validate --config /tmp/Caddyfile.new
sudo install -m 644 /tmp/Caddyfile.new /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Adding `flush_interval -1` prevents Caddy from buffering Server-Sent Events (SSE) and real-time push streams.

---

## Step 4 — End-to-End Verification

Every security and availability requirement was verified with explicit HTTP checks:

```bash
# 1. Public TLS & health endpoint
curl -fsS https://ntfy.homelab.example.com/v1/health
# -> {"healthy":true,"role":"active"}

# 2. Confirm anonymous publishing is blocked (must return 403)
curl -s -o /dev/null -w "%{http_code}\n" -d "anon test" https://ntfy.homelab.example.com/homelab-alerts
# -> 403

# 3. Confirm authenticated push succeeds via wrapper script (with LAN fallback)
ntfy-send -t homelab-alerts -T "Alerting Online" "HTTPS push verified."
```

## Key Lessons for Support & Helpdesk Work
- **Check the actual error before rebuilding:** `docker inspect` revealed the `/tmp` bind-mount failure in seconds.
- **Isolate layers during TLS failures:** Checking DNS (`dig`) first proved the issue was local to Caddy rather than the registrar or ISP.
- **Always test the negative security case:** Verifying an unauthenticated POST returned `403` confirmed the public endpoint wasn't accidentally open.
