---
title: "Late-Night Homelab Tuning: Going 100% Local on AI Housekeeping, Wiring Smart-Home MCPs, and Safely Upgrading Docker 29"
date: "2026-12-19"
category: "Lab Notes"
summary: "Walking through a real two-day homelab tuning session: fixing a sneaky HTTP 402 cloud fallback, discovering why my GPU lost a compression race to a tiny CPU model, wiring Home Assistant & Colab MCP tools cleanly, and finally unholding Docker 29 without breaking my UI."
stack: "Ubuntu 24.04 / 26.04 · Docker 29 · llama.cpp · systemd · MCP · Home Assistant · fwupd"
takeaway: "Good troubleshooting isn't just about making things work once—it's about checking logs before upgrading, knowing when NOT to force a firmware flash, and tuning your tools around how you actually use them."
tags: [Homelab, Troubleshooting, Linux, Docker, Local-AI, MCP]
---

I try not to treat my local AI agent like a chatbot. Most of the time I just want it quietly watching my containers, keeping my documentation tidy, and giving me a quick, straight answer when I ask a simple question about my home network or smart-home sensors.

Over the last couple of days, though, a handful of real-world quirks stacked up all at once—a surprise `HTTP 402` billing error in my logs, a GPU that mysteriously lost a speed race to a tiny CPU model, two new MCP integrations that fought me on environment variables, a VPN container quietly losing port forwarding, and a set of Docker packages I had held back for months because I didn't want to break my dashboard UI.

Instead of rushing through fixes and hoping for the best, I worked through them one by one. Here's how it went, what tripped me up, and what actually worked.

---

## 1. Catching a Silent `HTTP 402`—and Why My GPU Lost to a Tiny CPU Helper

When I checked my gateway logs with `journalctl`, everything looked healthy on the surface until I spotted a string of `HTTP 402 (payment_required)` warnings. My cloud API's prepay wallet had hit `$0`, so background housekeeping tasks (`compression`, `title_generation`, and post-turn review) were failing over straight onto my main local model on `:8081`—and triggering a 10-minute compression timeout.

At first, that felt backwards. Why couldn't my discrete 8 GB GPU compress a conversation faster than a tiny 2B model running on CPU?

Looking closely at the live `llama-server` slot logs gave me the answer—and it was a great reminder to always trust telemetry over intuition:

1. **Hybrid offload isn't pure VRAM:** My 35B MoE model doesn't fit entirely inside 8 GB of VRAM, so 26 expert layers spill into system RAM. It's fast enough for main turns, not for giant parallel background jobs.
2. **Single-slot KV cache eviction (`--parallel 1`):** Because `:8081` only holds one active slot, asking it to summarize a chat mid-session uses a different system prompt—wiping the warm conversation cache and forcing it to re-read tens of thousands of tokens twice.
3. **Separate lane, zero contention:** My tiny 2B helper on `:8082` runs on idle-priority CPU threads (`0 MiB VRAM`, reasoning disabled) in its own dedicated process.

Repointing `auxiliary` tasks (`compression`, `title_generation`, `background_review`) to `http://127.0.0.1:8082/v1` eliminated the `402` errors completely. In live traffic, title generation finished in **2.18 seconds**, and full context compaction completed in **1m 54s** (`1,286 tok/s` prompt evaluation on CPU) without ever touching `:8081`'s GPU cache—and for **$0/month**.

### Tuning Compaction Around How I Actually Work

Once I added more MCP tool servers, I noticed something else in the slot timings: a brand-new session now starts around **15,000 tokens** just from tool schemas and persistent memory. With my old `32,000`-token compression threshold, a single large sensor-history JSON query could trigger compaction after just two turns!

Bumping the threshold from `32000` to **`48000`** (`0.75` of my `65,536` context window) doubled my working room for quick 2–4 turn questions while still leaving ~17.5K tokens of safety headroom below the hard limit.

```yaml
compression:
  enabled: true
  threshold: 0.75
  threshold_tokens: 48000
```

---

## 2. Wiring Home Assistant & Colab MCPs (Without Breaking Secrets Hygiene)

I wanted my local agent to query my Home Assistant instance (`http://192.0.2.81:8123` in this sanitized example) and connect to Google Colab notebooks over the Model Context Protocol (MCP). Installing both locally via `uv tool install` kept startup snappy (~1–2s instead of re-fetching packages every run).

Two practical gotchas stood out:

- **Sanitized stdio environments strip desktop display vars:** The Colab MCP server launches a local browser tab to authorize its WebSocket bridge. When spawned by a background systemd service, the MCP runner intentionally scrubs environment variables—including `DISPLAY`, `WAYLAND_DISPLAY`, and `DBUS_SESSION_BUS_ADDRESS`. Without those explicitly whitelisted in the server's `env` block, the browser silently failed to open and the tool timed out after 60 seconds.
- **Keep long-lived tokens out of config files:** For `ha-mcp`, I stored the Home Assistant Long-Lived Access Token strictly in a `chmod 600` `.env` file and referenced `${HOMEASSISTANT_TOKEN}` in YAML. Before enabling the server, I tested the token directly against `/api/`:

```bash
# Verify Home Assistant REST API auth before enabling the MCP server
curl -sS -o /dev/null -w "HTTP %{http_code}\n" \
  -H "Authorization: Bearer ${HOMEASSISTANT_TOKEN}" \
  http://192.0.2.81:8123/api/
# -> HTTP 200
```

That quick pre-flight check immediately caught an accidental double-paste in `.env` (`367` chars instead of a standard `183`-char JWT) that would have caused confusing `401` errors later. Once trimmed, `hermes mcp test home-assistant` connected in `2.7s` and discovered **77 Home Assistant tools**.

> [!TIP] Skip Entity-Hunting Loops with Persistent Memory
> Home Assistant instances easily accumulate 200+ entities whose internal IDs don't always match friendly names. Saving the exact entity IDs for frequent queries (like room climate sensors or lights) into persistent memory—and explicitly telling the agent to prefer `ha_get_state` over huge raw history dumps—keeps local LLM responses fast and avoids bloating the context window.

---

## 3. Finally Unholding Docker 29 on My Mini PC—and Knowing When to Skip Firmware

Months ago, I put an `apt-mark hold` on all six Docker packages on my always-on Ubuntu 24.04 mini PC because Docker Engine 29 raised its minimum client API version to `1.44`, breaking older dashboard UIs that still spoke `1.43`.

Before unholding anything, I checked my prerequisites read-only:

```bash
# 1. Confirm which packages are held and what version is queued
apt-mark showhold
apt-cache policy docker-ce

# 2. Verify the systemd API-floor drop-in is already in place
sudo cat /etc/systemd/system/docker.service.d/override.conf
# [Service]
# Environment="DOCKER_MIN_API_VERSION=1.24"
```

Because `DOCKER_MIN_API_VERSION=1.24` was already active (and I had already proven the exact same Docker `29.10.2` + dashboard combo worked on my main workstation), I unheld the packages, ran a non-interactive `apt-get upgrade`, reloaded systemd, and verified all 13 containers and core services came right back up with zero API version errors and `0` packages remaining.

### The Firmware Check That Saved Me from Risky NVRAM Writes

While I was in maintenance mode, I also checked `fwupdmgr get-updates` on the mini PC. No BIOS or SSD updates existed on LVFS, and the only queued item was a Microsoft **UEFI Secure Boot `dbx`** revocation update—which `fwupdmgr` itself refused with:

```text
Update Error: Not enough efivarfs space, requested 30.7 kB and got 13.2 kB
```

Checking `mokutil --sb-state` confirmed **Secure Boot is disabled** on that headless Linux server anyway. Rather than trying to force-clear UEFI NVRAM variables on an older mini PC BIOS, leaving `UEFI dbx` untouched was the safe, disciplined call.

---

## 4. Two Bonus Watchdog Wins: VPN Port Forwarding & a Fake `.exe` Download

While reviewing my automated watchdog logs, two real issues popped up that were worth fixing permanently—and teaching the watchdog to catch automatically next time:

1. **Silent NAT-PMP port-forwarding failure:** Docker reported my VPN-tunneled BitTorrent container as `healthy`, yet `natpmpc` inside the tunnel was returning `errno=111 'Connection refused'` because the country pool I used kept rotating onto non-NAT-PMP nodes (and UDP suffered heavy packet loss on my link). Switching `OPENVPN_CONFIG` to a verified NAT-PMP `.tcp` endpoint immediately restored `0%` packet loss and an active forwarded port. I also upgraded my health script to alert automatically after 5 consecutive `natpmpc` failures instead of waiting for the whole container healthcheck to fail.
2. **Stalled import = fake `.exe` payload:** My media-stack monitor flagged a completed download stuck in `importPending`. Inspecting the folder read-only (`ls -lh`, never executing anything) revealed an 808 MB `.exe` masquerading as a video file. Removing and blocklisting it via API cleaned the queue in seconds, and I added that exact read-only inspection step to my operations runbook.

---

## 5. The Final Surprise: Cutting Cold Turns from ~7 Minutes to Under 60 Seconds

Right when I thought I was done for the night, I realized my fresh chats were still sluggish—sometimes taking several minutes on a simple question because an agent spends far more time **reading** its 15K-token prompt (prefill) than writing the answer.

Two quick, zero-cost tweaks completely changed how responsive my 8 GB GPU rig feels:

1. **Disabling `code_execution` (`execute_code`):** Local 35B models tend to over-use programmatic Python wrappers and narrate in circles instead of just calling `terminal` or an MCP tool directly. Turning off just `code_execution`—while measuring and keeping my other optional toolsets (`browser`, `vision`, `tts`, `computer_use`, which only cost ~1,091 tokens / ~3s cold start thanks to deferred Tool Search)—immediately cut out the rambling:

```bash
hermes tools disable code_execution
```

2. **Tuning `llama.cpp` micro-batch size (`-b 2048 -ub 2048`):** By default, `llama-server` uses `-b 2048` with a smaller physical micro-batch of `-ub 512`. On an 8 GB card with ~1.15 GiB VRAM left, jumping straight to `4096` risks an OOM—so I benchmarked `-b 2048 -ub 2048` on a matching ~4,225-token uncached prompt:

| Setting | Prompt Tokens | Prefill Time | Prefill Speed | Gain |
| :--- | :---: | :---: | :---: | :---: |
| **Before** (`-b 2048 -ub 512` default) | `4,222` | `19.05s` | `221.59 tok/s` | Baseline |
| **After** (`-b 2048 -ub 2048`) | `4,225` | **`11.52s`** | **`366.63 tok/s`** | **+65.5% faster** |

No VRAM errors, no model downgrade—and when I opened a fresh session and ran a multi-node SSH health check across my workstation and mini PC, the entire cold-start turn finished in **under a minute**.

---

## Wrapping Up

By the end of the night, my local agent was back to **$0/month** with zero `402` errors, `48K` breathing room before compaction, **+65.5% faster prompt reading** with sub-60-second cold starts, 77 Home Assistant tools wired cleanly, Docker `29.10.2` running smoothly on both Ubuntu hosts, and a smarter watchdog that catches silent NAT-PMP drops before they linger for days.

That's honestly my favorite part of running a homelab for IT support practice: every single quirk—a double-pasted JWT, a scrubbed `DISPLAY` variable, a tight `efivarfs` partition, or a misleading "healthy" container badge—is the exact kind of real-world troubleshooting muscle you use on a helpdesk every day.
