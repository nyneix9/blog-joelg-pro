---
title: "Exposing an Internal Webapp Safely Behind Caddy HTTPS, Scoped UFW Rules & Auth Gate"
date: "2026-12-16"
category: "Runbook"
summary: "Connecting a mobile client remotely to a local workstation gateway over HTTPS while keeping internal AI ports strictly loopback-only, scoping UFW to the reverse proxy IP, and verifying 401 auth enforcement."
stack: "Ubuntu 26.04 · UFW · systemd · Caddy 2.6 · Porkbun DDNS · TLS 1.2/1.3"
takeaway: "Never expose internal backend ports directly—terminate TLS on the reverse proxy, restrict host firewall ingress solely to the proxy's LAN IP, trust only that exact proxy IP for forwarded headers, and verify 401 on unauthenticated API routes."
tags: [Security, Reverse-Proxy, Firewall, Linux, Networking]
---

## Problem / Goal

I needed my mobile app to connect securely over HTTPS (`https://hermes.homelab.example.com`) to the gateway running on my Ubuntu 26.04 workstation (`192.168.0.110`), routed through my existing Caddy reverse proxy on the mini PC (`192.168.0.114`)—while keeping internal LLM inference ports (`127.0.0.1:8081` and `:8082`) **strictly loopback-only**.

---

## Step 1 — Inspecting Before Changing Anything

Checking listening sockets (`ss -tlnp`) and CLI help surfaced three important facts before touching a single file:
1. The standalone dashboard (`:9119`) was deprecated in favor of the **gateway Webapp** on **`9120`**.
2. The gateway was running manually on a random ephemeral loopback port rather than as a boot-persistent systemd user service.
3. Ubuntu's `ufw` firewall was active, meaning port `9120` needed an explicit, narrowly scoped rule.

---

## Step 2 — Hardened Workstation Configuration (`192.168.0.110`)

### 1. Bind Only the Gateway Webapp & Declare Trusted Proxy
In `~/.hermes/config.yaml`, I enabled the Webapp on the workstation's LAN address (`192.168.0.110:9120`—which also binds a loopback companion on `127.0.0.1:9120` for local tools) and trusted **only** the Caddy host's exact IP (`192.168.0.114`) for `X-Forwarded-*` headers:

```yaml
webapp:
  enabled: true
  host: "192.168.0.110"
  port: 9120
  public_url: "https://hermes.homelab.example.com"

dashboard:
  trusted_proxies:
    - "192.168.0.114"
```

### 2. Enable Password Auth & Boot-Persistent Service
To avoid plaintext secrets ever touching config files or logs, I generated a random password locally and set it interactively—storing only an `scrypt` password hash—then built the Webapp bundle and installed the systemd user service:

```bash
openssl rand -base64 18
hermes webapp password --username labuser
hermes webapp --build-only
hermes gateway install --start-on-login --start-now
```

### 3. Scope UFW Strictly to the Reverse Proxy IP
Instead of opening port `9120` to the entire LAN (`ufw allow 9120`), I restricted ingress solely to the Caddy server at `192.168.0.114`:

```bash
sudo ufw allow from 192.168.0.114 to any port 9120 proto tcp
```

---

## Step 3 — Porkbun DDNS & Validated Caddy Reverse Proxy (`192.168.0.114`)

After adding `hermes` to `porkbun-ddns`, I staged and pre-validated the Caddy block (using `flush_interval -1` for WebSockets/SSE streaming and `600s` read/write timeouts for long local-model responses):

```caddyfile
hermes.homelab.example.com {
	reverse_proxy 192.168.0.110:9120 {
		flush_interval -1
		transport http {
			dial_timeout 10s
			read_timeout 600s
			write_timeout 600s
		}
	}
	tls {
		protocols tls1.2 tls1.3
	}
}
```

```bash
caddy validate --config /tmp/Caddyfile.hermes
sudo install -m 644 /tmp/Caddyfile.hermes /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

---

## Step 4 — Full Verification Checklist

Every network boundary, socket binding, TLS cert, and auth gate was verified end-to-end:

```bash
# 1. Confirm public DNS points to WAN IP
dig +short hermes.homelab.example.com @1.1.1.1
# -> 203.0.113.10

# 2. Confirm internal AI ports remain loopback-only while :9120 serves LAN + loopback
ss -tlnp | grep -E ':(8081|8082|9120)\b'
# -> 127.0.0.1:8081       llama-server
# -> 127.0.0.1:8082       llama-server
# -> 127.0.0.1:9120       hermes
# -> 192.168.0.110:9120   hermes

# 3. Confirm reverse proxy reaches :9120 over LAN and hits login redirect
ssh casa 'curl -sS -I http://192.168.0.110:9120/'
# -> HTTP/1.1 302 Found | location: /login?next=%2F

# 4. Confirm public HTTPS TLS + unauthenticated API rejection (401)
curl -sS -I https://hermes.homelab.example.com/
# -> HTTP/2 302 | server: Caddy | location: /login?next=%2F

curl -sS -o /dev/null -w "HTTP %{http_code}\n" https://hermes.homelab.example.com/api/sessions
# -> HTTP 401
```

Finally, I added `https://hermes.homelab.example.com/` to the 15-minute `homelab_watchdog.sh` probe so any future certificate or upstream issue triggers an immediate `ntfy` alert.
