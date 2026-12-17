---
title: "Building a Local AI Agent Stack: llama.cpp (Vulkan + AVX-512), Hermes Agent & a Human-in-the-Loop Obsidian Wiki"
date: "2026-12-12"
category: "Runbook"
summary: "Compiling llama.cpp from source for an 8 GB Intel Arc A750, tuning a 35B MoE model with a gaming VRAM guardrail, integrating Hermes Agent, and wiring a Git-backed Medallion Obsidian LLM Wiki with isolated CouchDB LiveSync."
stack: "Ubuntu 26.04 · llama.cpp (Vulkan/AVX-512) · Intel Arc A750 · systemd · Hermes Agent · Obsidian · CouchDB LiveSync · SSH"
takeaway: "You can run a capable 35B MoE local agent on an 8 GB workstation GPU without sacrificing gaming performance—by splitting layers across Vulkan + AVX-512, keeping the service on-demand with a trap-based VRAM guardrail, and anchoring long-term memory in a Human-in-the-Loop Git wiki."
tags: [Local-AI, Linux, systemd, Automation, Troubleshooting, Security]
---

## Problem / Goal

My primary Ubuntu 26.04 workstation (`192.168.0.110`, Intel Core i7-11700K, 64 GB RAM, **Intel Arc A750 8 GB**) pulls triple duty as a desktop/gaming rig (including Moonlight/Sunshine streaming), a local media host, and a homelab control box. I wanted to add a **100% local AI agent workflow** using **Hermes Agent** and an **Obsidian LLM Wiki** without breaking any of those roles:

1. **Zero idle VRAM impact on gaming:** An 8 GB GPU cannot permanently hold a local LLM while launching Steam/Proton games.
2. **Maximum local model quality on 8 GB VRAM:** Leverage both Vulkan GPU acceleration on the Arc A750 and the i7-11700K's native **AVX-512 / VNNI / VBMI2** instructions to run a 35B Mixture-of-Experts (MoE) model cleanly within ~6.8 GiB VRAM.
3. **Persistent, audited long-term memory:** Keep short-lived chat sessions fast while storing verified homelab documentation in a **Human-in-the-Loop (HITL) Obsidian vault** synced across devices without exposing private notes or credentials.

---

## Phase 1 — Compiling `llama.cpp` with Vulkan + Native AVX-512

Because prebuilt Linux binaries rarely combine current Intel Vulkan support with native Rocket Lake AVX-512 tuning, I built `llama.cpp` directly from source after installing `spirv-headers` and `glslang-tools`:

```bash
cmake -B build \
  -DGGML_VULKAN=ON \
  -DGGML_NATIVE=ON \
  -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release -j"$(nproc)"
```

Confirming Vulkan device detection immediately verified the discrete GPU (`Intel(R) Arc(tm) A750 Graphics (DG2)`, Mesa 26.3.2, ReBAR enabled) alongside native AVX-512/VNNI CPU kernels.

### Tuning Qwen4-35B-A3B for 8 GB VRAM
I pulled the **Qwen4-35B-A3B** (ISTA GSQ-RCO `IQ3_XXS`, 14.47 GiB + 38.15 GiB BF16 n-gram cache) MoE model. Because MoE models keep only a small subset of experts active per token, offloading selective expert tensors to CPU (`-ncmoe`) lets a 35B model fit comfortably inside 8 GB VRAM while keeping attention layers and KV cache on the GPU:

| Parameter | Final Value | Why |
| :--- | :--- | :--- |
| `-ngl 99 -ncmoe 26` | 26 MoE tensors on CPU | Holds VRAM around **~6.78 GiB** (~1.15 GiB safety headroom) with zero spill |
| `-fa 1 -ctk q8_0 -ctv q8_0` | Flash Attention + Q8 KV cache | Cuts KV memory footprint so a full **64K context** fits cleanly |
| `-c 65536 --parallel 1` | 64K single-slot context | Satisfies Hermes Agent's 64K context floor without dividing VRAM across unused slots |
| `--host 127.0.0.1 --port 8081` | Loopback-only `:8081` | Avoids port `:8080` collision with the local UniFi Network Controller |
| `--reasoning-effort low` | Explicit low reasoning | Prevents runaway thinking loops while keeping tool calls crisp |

Benchmarking with these flags achieved **`258.1 tok/s` prompt evaluation** and **`14.9 tok/s` generation** on a fresh context—and held **`13.3–13.4 tok/s`** even at **30,000 tokens of active context** with 97%–99.7% KV cache reuse between tool turns.

---

## Phase 2 — On-Demand systemd Service & Steam VRAM Guardrail

Rather than enabling `llama-server.service` at boot, I configured `~/.config/systemd/user/llama-server.service` as **disabled** (`Restart=on-failure`, `KillSignal=SIGINT`, `TimeoutStopSec=10`) and added lightweight shell helpers in `~/.bash_aliases`:
- `llm-on`, `llm-off`, `llm-status`, `llm-logs` for manual control.
- A `hermes()` bash wrapper that checks `systemctl --user is-active llama-server.service`, starts the backend automatically if stopped, waits for `http://127.0.0.1:8081/health` to return `200`, and then launches Hermes.

### Automated Gaming Guardrail (`~/.local/bin/llama-gamemode`)
To ensure launching a game always reclaims all 8 GB VRAM automatically—and restores the LLM server afterward *only* if it was running before—I deployed a trap-based wrapper script (co-authored by Hermes itself and code-reviewed before rollout):

```bash
#!/usr/bin/env bash
set -u
SERVICE="llama-server.service"

if [[ $# -eq 0 ]]; then
    systemctl --user is-active --quiet "$SERVICE" \
        && systemctl --user stop "$SERVICE" \
        || systemctl --user start "$SERVICE"
    echo "$SERVICE: $(systemctl --user is-active "$SERVICE")"
    exit 0
fi

was_active=false
if systemctl --user is-active --quiet "$SERVICE"; then
    was_active=true
    systemctl --user stop "$SERVICE"
    sleep 1   # allow Vulkan to release Arc A750 VRAM
fi

cleanup() {
    local rc=$?
    $was_active && systemctl --user start --no-block "$SERVICE"
    exit "$rc"
}
trap cleanup EXIT

"$@"
```

In Steam Launch Options, wrapping `gamemoderun` cleanly frees VRAM before the game initializes and hands the real game exit code back to Steam:

```text
/home/<user>/.local/bin/llama-gamemode gamemoderun %command%
```

> [!TIP] Avoid Duplicate Hooks
> Keeping VRAM release strictly in the Steam Launch Option (rather than duplicating it in Sunshine's Do/Undo commands) prevents double-firing and avoids unconditionally restarting `llama-server` after a gaming session when you hadn't been using AI beforehand.

---

## Phase 3 — Integrating Hermes Agent & Real Configuration Fixes

Installing Hermes Agent (`v1.0.0`, later updated cleanly to `v1.0.2`) isolated under `~/.hermes/` surfaced three subtle compatibility traps during end-to-end tool-call testing:

1. **Port `:8080` Conflict:** `llama-server` initially failed to bind `:8080` because the local Java **UniFi Network Controller** already owned it. Moving `llama-server` to `127.0.0.1:8081` resolved the collision cleanly.
2. **Invalid CLI / Jinja Flags:** Current `llama.cpp` master rejected `--np` (replaced by `--parallel 1`), and Qwen4's Jinja chat template rejected both `--reasoning-effort off` and `"medium"` (HTTP `400`). Checking the template showed valid enum values are strictly `low`, `high`, and `xhigh`.
3. **The `provider: "llamacpp"` Trap:** Setting `provider: "llamacpp"` caused Hermes to look for its own internally managed llama process instead of my systemd service. Switching `~/.hermes/config.yaml` to `provider: "custom"` pointed at `http://127.0.0.1:8081/v1` with `context_length: 65536` and `reasoning_effort: "low"` immediately restored reliable tool execution.

---

## Phase 4 — Human-in-the-Loop (HITL) Obsidian LLM Wiki & LiveSync

A chat session's context window is temporary working memory—long conversations eventually slow down prompt evaluation and accumulate noise. To give Hermes permanent, verifiable memory across fresh sessions, I built a Git-backed **Medallion Architecture** vault (`~/Documents/ObsidianVault`) paired with a custom `~/.hermes/skills/note-taking/agentic-librarian/SKILL.md` skill:

| Tier | Folder | Rules |
| :--- | :--- | :--- |
| **Vault-Private** | `00-Private/` | Hard boundary — never read, indexed, or synced by agents or LiveSync |
| **Bronze (Raw)** | `10-Raw/` | Immutable timestamped audits & notes committed to local Git |
| **Silver (Staging)** | `20-Review/proposals/` | AI-drafted entity/concept proposals carrying a `Proposal Metadata` callout for human review |
| **Gold (Verified)** | `30-Wiki/` | Authoritative compiled pages (`entities/`, `concepts/`, `synthesis/`), `index.md`, and `log.md` — written **only** after explicit human promotion |

### Multi-Node Sanitized Audits via Passwordless SSH
To populate the wiki without risking credentials, I generated an Ed25519 SSH keypair (`~/.ssh/id_ed25519`), deployed public keys with `ssh-copy-id`, and added host aliases (`ssh casa` → `192.168.0.114`, `ssh umbrel` → `192.168.0.128`) in `~/.ssh/config`.

Auditing both hosts produced sanitized Bronze snapshots (`10-Raw/notes/`) and Silver proposals that Hermes promoted to verified Gold pages (`Intel-Arc-A750`, `Casa-Mini-PC`, and `Dadbuntu`). During the `Dadbuntu` promotion, the local 3.25-bit Qwen4 model even performed accurate **cross-page consistency reasoning**—comparing `Dadbuntu` against `Casa-Mini-PC` and concluding that active Sonarr/Radarr containers on `Dadbuntu` paired with stopped copies on `casa` represented a migration rather than a contradiction.

### Isolated Self-Hosted LiveSync
Rather than merging the new AI wiki into my existing personal Obsidian notes, I installed Obsidian (`v1.15.1` native `.deb`, avoiding Snap sandboxing) and configured **Self-Hosted LiveSync** against my existing CouchDB instance (`https://sync.homelab.example.com`) using a **brand-new, separate database (`llm-wiki`)**:
- Excluded `^00-Private/` in LiveSync ignore patterns so private files never leave the workstation.
- Added `.obsidian/plugins/` to `.gitignore` so local Git tracks pure Markdown knowledge without plugin churn.
- Verified live sync across 69 initial documents while leaving pre-existing personal vaults completely untouched.

---

## Phase 5 — Troubleshooting "Stale" / Unresponsive Sessions After Hours Idle

After a few days of real use, returning to a Hermes terminal left open for several hours occasionally produced a `"stale"` error or an unresponsive prompt. Inspecting `~/.hermes/logs/agent.log`, `errors.log`, `gateway.log`, and `journalctl --user -u llama-server` isolated two distinct root causes:

1. **Idle Session Eviction:** Hermes evicts idle in-memory agent sessions after ~1 hour (`Agent cache idle-TTL evict`) and shuts down an auto-started unmanaged gateway after 10 minutes with no active client (`gateway.unmanaged_idle_exit_seconds: 600`). Leaving a TUI window open across sleep or idle windows leaves it pointing at a detached session—fixed immediately with `/resume` (or `/new` for a fresh topic).
2. **Silent Cold KV-Cache Rebuilds on Long Chats:** Returning to a 46-message (~34K-token) chat whose KV cache had been evicted dropped cache similarity to 21%, forcing `llama-server` to re-prefill ~27,000 tokens from scratch (~3 minutes at 165 tok/s). Because `provider: "custom"` doesn't stream `llama-server`'s prompt-progress events to the TUI, the terminal looked frozen—and interrupting it after 171 seconds tripped Hermes's stale-stream detector (`counted as stale after 171s with no output`).

> [!NOTE] Why Fresh Sessions Stay Fast with an LLM Wiki
> Starting a fresh Hermes session (`/new`) clears out 30K+ tokens of stale chat history so `llama-server` stays near its peak ~15 tok/s ceiling—while the `agentic-librarian` skill reads `30-Wiki/index.md` on demand to pull only the exact verified pages needed for the new task.

---

## Verification

```bash
# 1. Confirm loopback-only llama-server health & VRAM budget
curl -sf http://127.0.0.1:8081/health
systemctl --user is-active llama-server.service

# 2. Verify toggle wrapper frees VRAM cleanly and restores state
llama-gamemode   # stops service
llama-gamemode   # starts service

# 3. Verify Obsidian LLM Wiki Git history & clean Medallion boundaries
git -C ~/Documents/ObsidianVault log -n 4 --oneline
ls ~/Documents/ObsidianVault/30-Wiki/entities/
# -> Casa-Mini-PC.md  Dadbuntu.md  Intel-Arc-A750.md
```
