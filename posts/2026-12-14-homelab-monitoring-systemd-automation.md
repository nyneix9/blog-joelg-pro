---
title: "Zero-Noise Homelab Monitoring, systemd Scheduling & Catching the CPUQuota Trap"
date: "2026-12-14"
category: "Runbook"
summary: "Building lightweight multi-node Linux health checks, a Monday pre-stream readiness probe, and a CPU-only fallback service—plus debugging a systemd CPUQuota throttle and a REST API version mismatch."
stack: "Ubuntu 26.04 · Ubuntu 24.04 · Debian 13 · systemd · Bash · Python 3 · FFmpeg"
takeaway: "Use deterministic hash-checked probes so healthy ticks use zero compute, remember systemd CPUQuota scales per logical thread, and verify live API endpoints rather than assuming version parity."
tags: [Linux, Monitoring, Automation, systemd, Troubleshooting]
---

## Problem / Goal

Across three home-lab Linux hosts—my primary Ubuntu 26.04 workstation (`192.168.0.110`), an always-on Ubuntu 24.04 mini PC (`192.168.0.114`), and a Debian 13 node (`192.168.0.128`)—I wanted automated operational checks that:
1. Alert my phone via `ntfy` only when a container, disk mount, or Caddy HTTPS endpoint actually changes state.
2. Run a Monday evening pre-flight check (`17:45`, 45 minutes before a recurring `18:30` remote Roku stream) to confirm Jellyfin, VA-API hardware transcoding, media mounts, and DNS/TLS are healthy.
3. Keep background automation working without interfering with GPU VRAM or desktop/gaming workloads.

---

## Architecture — Deterministic Watchdogs First

Rather than running heavy background polling or waking an LLM on every tick, the probes output **timestamp-free, sorted status lines**. When everything is healthy, consecutive runs produce an identical SHA-256 hash and suppress any alert or agent turn:

```bash
# Verify deterministic output stability across two consecutive runs
H1=$(~/.hermes/scripts/homelab_watchdog.sh | sha256sum | awk '{print $1}')
H2=$(~/.hermes/scripts/homelab_watchdog.sh | sha256sum | awk '{print $1}')
[[ "$H1" == "$H2" ]] && echo "PASS: byte-identical"
```

| Check | Schedule (`America/New_York`) | What It Verifies |
| :--- | :--- | :--- |
| `homelab-watchdog` | Every 15 min | Multi-node SSH reachability, Docker container health, baseline-aware disk thresholds, 9+ public Caddy HTTPS endpoints |
| `monday-roku-preflight` | Mondays `17:45` | Jellyfin `:8096/health`, external HTTPS proxy, `/dev/dri/renderD128` VA-API encode profiles via `vainfo`, media mounts, GPU VRAM headroom |
| `media-stack-triage` | Every 2 hours | Read-only health/queue checks for Radarr, Sonarr, Prowlarr, and VPN-tunneled Transmission |

To guarantee schedules survive reboots without leaving an interactive terminal open, I enabled user lingering (`loginctl show-user <user> -p Linger` → `Linger=yes`) and deployed a systemd user timer ticking every 2 minutes.

---

## Real Bugs Caught During Live Verification

### Bug 1: The systemd `CPUQuota=40%` Trap
To provide a 0-VRAM CPU-only fallback service (`llama-fallback.service` on `127.0.0.1:8082`, `-ngl 0 -t 4`) whenever the discrete 8 GB Arc A750 GPU is reserved for gaming, I initially added `CPUQuota=40%` alongside `Nice=19` and `CPUSchedulingPolicy=idle`.

Benchmarking immediately showed a sluggish **`1.92 tok/s`**. Why? On an 8-core / 16-thread CPU (i7-11700K), systemd interprets `100%` as **one single logical core**, not the whole processor—so `CPUQuota=40%` forced all 4 threads to share **0.4 of one core**!

Removing `CPUQuota` and relying on `-t 4`, `Nice=19`, `CPUSchedulingPolicy=idle`, and `IOSchedulingClass=idle` immediately raised throughput to **`14.9 tok/s` generation** and **`106.3 tok/s` prompt processing** with **0 MiB GPU VRAM** used.

### Bug 2: Hardware vs. Software Video Encoding Reality Check
While testing an off-hours FFmpeg AV1 batch helper for newly added Blu-ray/DVD rips, live testing caught two hardware realities:
- `av1_qsv` failed with `Error creating a MFX session: -9` (no OneVPL runtime), while native Intel VA-API (`av1_vaapi` via `iHD` on `/dev/dri/renderD128`) worked immediately.
- Even better, for archival file size matching x264 10-bit quality, software **`libsvtav1` 10-bit** (running AVX-512 overnight at `Nice=19` with film-grain synthesis) produced dramatically smaller files than hardware AV1. A 20-second sample test of a 5.40 GiB DVD remux projected **~0.33 GiB** with auto-cropped `720x360` framing and `Same as source` TV color range.
- To prevent long overnight encodes from ever hitting cron script timeouts, the cron wrapper launches the encoder inside a detached transient unit (`systemd-run --user --unit=av1-encode`) and guards against active Sunshine/Steam sessions plus `< 50 GiB` free disk space.

### Bug 3: REST API Version Mismatch & Live Cloud Model Deprecation
Running live verification after loading API keys into `~/.hermes/.env` caught two silent failures that static config checks missed:
1. **Prowlarr returned HTTP `404`:** Radarr and Sonarr expose `/api/v3/health`, whereas Prowlarr uses **`/api/v1/health`**. Updating the probe resolved it to `MEDIA_STATUS: OK`.
2. **Retired cloud fallback model:** Running `hermes fallback check --live` caught an HTTP `404` on an older Gemini Flash slug; updating the config immediately brought both local and cloud fallbacks to `ready`.

> [!NOTE] Baseline Cutoff Safety
> Before enabling any automated batch job against an existing media directory, I froze all 568 pre-existing filenames into an ignore manifest (`oc_baseline_2026-12-14.txt`). That ensures legacy files are never accidentally processed—even if file timestamps change—while newly added files are queued cleanly.

---

## Verification

```bash
# Confirm hardware VA-API profiles on /dev/dri/renderD128
vainfo | grep -iE 'Driver|H264High|HEVCMain|AV1Profile0'

# Confirm all scheduled jobs pass health audit
hermes cron doctor
# -> Cron doctor found no issues

# Confirm read-only media stack probe succeeds
python3 ~/.hermes/scripts/media_stack_check.py
# -> MEDIA_STATUS: OK / ISSUES: none
```
