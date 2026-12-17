---
title: "Root-Cause Analysis: Diagnosing a 'Hung' Local AI Service, Runaway Loops & 92°C Spikes"
date: "2026-12-16"
category: "Incident RCA"
summary: "How I diagnosed an unresponsive local LLM CLI session using journalctl, live slot inspection, and sysfs thermal sensors—then eliminated infinite generation loops, 600s compression timeouts, and post-turn CPU heat."
stack: "Ubuntu 26.04 · llama.cpp · systemd · SQLite · Linux sysfs Sensors"
takeaway: "A 'frozen' client is often a healthy server trapped in unbounded work. Always check live slot metrics, error logs, and thermal sensors before restarting blindly."
tags: [Troubleshooting, Linux, Performance, Local-AI, systemd]
---

## Incident Summary

During a long multi-step troubleshooting session on my Ubuntu workstation, the interactive CLI appeared completely hung for over 20 minutes. Shortly afterward, CPU package temperatures climbed to **`92°C`** even after my interactive prompt appeared to finish.

Instead of force-killing everything and hoping it wouldn't recur, I walked through structured root-cause analysis.

---

## Step 1 — Diagnostics (Proving What Was Actually Stuck)

Checking running processes, systemd journals, and the local inference server's `/slots` diagnostic endpoint immediately proved the CLI was **not** crashed:

```bash
# Inspect active generation slot on :8081
curl -sS http://127.0.0.1:8081/slots | python3 -m json.tool

# Check recent server timing logs
journalctl --user -u llama-server.service --no-pager -n 12

# Read live CPU/NVMe/GPU temperatures from sysfs
for z in /sys/class/thermal/thermal_zone*; do
  printf "%-18s %.1f°C\n" "$(cat "$z/type")" "$(awk '{print $1/1000}' "$z/temp")"
done
```

What the telemetry revealed:
1. **Unbounded token generation (`n_remain: -1`):** Slot `0` on `:8081` was still streaming at `13.15 tok/s`, already past **`13,142` generated tokens** (~17 minutes straight) inside a hidden thinking/repetition loop.
2. **Failover cascade:** Restarting `:8081` without cancelling the in-flight request caused the client to fail that exact same turn over to the CPU fallback on `:8082`—which *also* had `n_remain: -1` and immediately generated `4,700+` tokens!
3. **Context bloat (55K / 64K tokens):** Inspecting the session history showed a resumed 377-message conversation (`55,378` prompt tokens). Cold prompt evaluation took nearly 6 minutes before hitting `65,583 > 65,536` (`exceed_context_size_error`).
4. **600-second compression stalls & post-turn `92°C` spike:** Reviewing `errors.log` showed two background side tasks (`compression` and post-turn `background_review`) were defaulting onto the single-slot (`--parallel 1`) `:8081` server—timing out at `600s`, evicting the GPU KV cache, and keeping 8 AVX-512 CPU threads pegged at `92°C` after the user turn had already finished.

---

## Step 2 — Targeted Fixes & Guardrails

Each root cause got a specific, verifiable fix:

| Root Cause | Fix Applied | Result |
| :--- | :--- | :--- |
| Infinite token / thinking loops (`n_remain: -1`) | Added `--repeat-penalty 1.05 --reasoning-budget 2048 -n 8192` on `:8081` and `--repeat-penalty 1.05 -n 4096` on `:8082` | Hard upper bound on every turn; loops cannot spin indefinitely |
| Context growing to 55K–65K | Lowered `compression.threshold_tokens` to `32000` | Compacts early before prefill latency degrades |
| `600s` compression timeouts & `92°C` post-turn heat | Offloaded `auxiliary.compression`, `title_generation`, and `background_review` to a fast low-latency cloud Flash-Lite model | Side tasks finish in ~2–3s; `:8081` KV cache stays warm and CPU stays cool |
| Multi-hour session sprawl | Built a reusable `/checkpoint` skill that writes a `<120`-line Git-committed handoff note before `/new` and reloads it cleanly via `/checkpoint resume` | Fresh sessions re-hydrate in seconds instead of replaying 377 messages |

> [!WARNING] Watch for Command Collisions
> I initially named the handoff skill `/handoff`, and `errors.log` immediately flagged a collision with a built-in core command. Renaming it to `/checkpoint` resolved the collision cleanly—another reminder to always verify logs after registering new commands.

---

## Step 3 — Verification

```bash
# Confirm both local inference slots are idle at 64K context
for port in 8081 8082; do
  echo -n ":$port -> "
  curl -sS "http://127.0.0.1:${port}/slots" | python3 -c \
    'import sys,json; print([(s["id"], s["is_processing"], s["n_ctx"]) for s in json.load(sys.stdin)])'
done
# -> :8081 -> [(0, False, 65536)]
# -> :8082 -> [(0, False, 65536)]

# Confirm live fallback chain health (local CPU -> cloud primary -> cloud backup)
hermes fallback check --live
```

Running `/checkpoint resume` on a clean session immediately confirmed the workflow: it loaded the handoff note, executed read-only cross-node checks across all three hosts, drafted a clean Markdown proposal, and committed only its target file—with zero runaway loops and zero context overflows.
