# Phase 4: Speed

Goal: make Coco much faster without making her answers worse. Every change is checked
against the eval suite (20 cases × 3 repeats at temperature 0.9, currently 20/20) plus the
Gmail/GitHub replays. **If the score drops, the change doesn't ship.**

## Status

Steps 1 and 2 are done, plus two server fixes found while measuring them. Same 7-turn conversation
(`speed_bench.py --personal`, temperature 0):

| Turn | Before | After |
|---|---|---|
| startup check | 115.4 s | 33.3 s |
| greeting | 104.4 s | 1.1 s |
| memory answer | 1.4 s | 1.0 s |
| notes list+read | 13.6 s | 7.8 s |
| remember | 122.7 s | 5.7 s |
| follow-up | 1.8 s | 1.2 s |
| gmail search | 56.8 s | 14.0 s |
| github repos | 109.0 s | 25.7 s |
| **total (7 turns)** | **409.7 s** | **56.5 s** |

What did it, from biggest gain to smallest:
1. **`-fa off`.** llama-server's default (`auto`) turns flash attention on, and on the RX 5700 XT
   (Vulkan, no matrix cores) it's ~9× slower once the conversation is a few thousand tokens long:
   a 1,390-token read at 6.5k depth ran at 17 t/s with it and 162 t/s without (`llama-bench -d 6500`).
   This was the cause of the slow Gmail/GitHub turns even when the cache hit. Cost: generation deep
   into a conversation drops from ~17 to ~14 t/s, far outweighed by the gain in reading speed.
2. **Frozen system prompt per conversation + `-np 1`.** These removed the full re-reads. The server ran 4 slots,
   and each `remember` rewrote the system prompt.
3. **Warm start.** The startup check now uses the real system prompt, so the first turn finds it cached.
4. **`GGML_OP_OFFLOAD_MIN_BATCH=512`.** Reads under 512 tokens stay on the CPU instead of copying
   weights to the GPU: 64-token reads went from 29 to 84 t/s, and long reads didn't slow down.

Takeaway 2 below turned out to be wrong: one server flag (flash attention) gave the biggest win.
The benchmarks before that point had used `-fa 1` or shallow contexts, so they missed it.

## Where the time went (before Phase 4)

Measured on this PC (Ryzen 7 5700X, 32 GB RAM, RX 5700 XT 8 GB, Vulkan llama.cpp b12321).

The model file (Qwen3-30B-A3B Q4_K_M, 17.3 GB) doesn't fit in 8 GB of VRAM. llama.cpp's
`--fit` already does the best split: attention plus the experts for 10 layers go on the GPU,
and the experts for the other 38 layers stay in system RAM.

From `logs/*.jsonl` (22 real turns):

| | Speed | What it means |
|---|---|---|
| Writing the reply | **~17 tokens/s**, steady | A 500-token answer takes ~30 s |
| Reading the prompt, cache hit | 1,000–4,000 tokens/s (effective) | Only new tokens are read |
| Reading the prompt, cache **miss** | **70–150 tokens/s** | The whole conversation is re-read |

The slowest turns (124 s, 171 s) were all cache misses. In those turns 10–11k prompt tokens
were re-read at ~80 tokens/s. Generation was only 5–8 s of each.

`llama-bench` results:

| Config | Prompt read (pp) | Generation (tg) |
|---|---|---|
| 30B-A3B, ubatch 512 (current) | 152 t/s @1k, 54 t/s @4k | 19 t/s |
| 30B-A3B, ubatch 2048 / 4096 | 62 / 63 t/s @4k | 17 / 18 t/s |
| 30B-A3B, GPU op-offload off | 117 t/s @1k (worse) | — |
| **Qwen3.5-9B Q4_K_M, fully on GPU** | **286 t/s @4k** | **52 t/s** |

Takeaways:

1. **Cache misses** are the worst problem: they cause minutes-long turns. Fixing them costs no quality.
2. Server flag tuning (batch size, op offload) gives only small gains. The defaults are already
   close to the best for this model on this hardware.
3. The only large raw-speed gain is a model that fits entirely in VRAM: **~5× faster prompt
   reading, ~3× faster writing**. That must be proven on the evals before switching.
4. Speculative decoding (draft models, n-gram, MTP) is reported to give no gain, or to make things
   slower, on MoE models whose experts sit in system RAM. Skip it.

## Plan

### Step 1: Measure (no behavior change)
- [x] Log `cache_n` and `prompt_n` from llama-server's `timings` for each step, so every trace
      shows whether the cache was hit. Today's logs have to infer this from tokens/s.
- [x] Add `speed_bench.py`: a fixed set of turns run against the live server. The set covers a
      greeting, a memory answer, notes list+read, a Gmail search and a GitHub repo list. Report
      wall time, time to first token, prompt/gen ms and cache hits per turn, and save the
      results as a baseline so later steps can be compared.
- [x] Start llama-server with `--log-file logs/llama-server.log`, so cache decisions can be read
      after the fact.

### Step 2: Stop re-reading what was already read (biggest win, no quality cost)
- [x] **`-np 1` in coco.bat.** With the auto default (several slots), a request can land on a slot
      that doesn't hold Coco's conversation, which means a full re-read. Coco has one user, so
      one slot makes cache reuse deterministic.
- [x] **Freeze memory + persona for the session.** Memory sits in the middle of the system prompt,
      so every `remember` invalidates the tool list and the whole conversation after it. Snapshot
      both when a chat starts and refresh them only on a new chat (or restart). Nothing is lost:
      a fact saved with `remember` is already in the conversation as the tool call. Hand edits
      to memory.md mid-chat apply from the next chat (documented in mcp-setup.md).
- [x] **Let the startup check warm the cache.** `check_tools_reach_model()` uses a placeholder
      memory, so its work is thrown away. Use the real system prompt and send the with-tools request
      last. The first real turn then starts warm and skips reading ~4–5k tokens (~30–40 s cold).
- [x] Verify with the Step 1 benchmark: every non-first step should show a cache hit.
- [x] (Found while measuring) `-fa off` and `GGML_OP_OFFLOAD_MIN_BATCH=512`. See Status.

Expected: the 2–3 minute turns go away. Tool turns settle at roughly 10–25 s.

### Step 3: Feel faster (stream the reply)
- [x] Stream responses (`stream=True`) and print reply text as it arrives. Tool calls are
      accumulated from the deltas exactly as now. Total time stays the same, but the first words
      show up in ~1 s instead of after the whole reply (10–30 s for long ones).
- [x] Keep the trace record identical, so evals and logs don't change. Evals can keep the
      non-streaming path. (The trace gains one field, `first_text_ms`.)
- [x] (Found while measuring) `BASE_URL` uses `127.0.0.1`, not `localhost`. On Windows `localhost`
      tries IPv6 first, llama-server only listens on IPv4, and every new connection waited ~2 s
      for the fallback (2.8 s vs 0.75 s for the same short call).

Result: 7-turn bench 56.5 s → 47.8 s total. Short replies start in 0.3 s. Tool turns show their
first words 3–6 s before they finish.

### Step 4: Trial a model that fits in VRAM (biggest raw speedup, must earn it)

**Result (2026-11-20): rejected. Coco stays on Qwen3-30B-A3B.** Qwen3.5-9B Q4_K_M, fully on the GPU,
same flags (`-np 1 -fa off`), evals at 3 repeats and temperature 0.9:

| | 30B-A3B | 9B, thinking off | 9B, thinking on |
|---|---|---|---|
| Eval score | **20/20** | 17.7/20 | 19/20 |
| Avg eval turn | 4.1 s | 1.7 s | 4.5 s |
| 7-turn speed bench | 56.5 s | 29.9 s | — |
| Reading / writing at 6.5k depth | 160 / 14 t/s | 454 / 48 t/s | same |

- Thinking off: it said "saved" without calling `remember` and invented the time instead of
  calling `current_time`, even when told to use the tool (it failed the startup check).
- Thinking on fixes the tool calls, but it writes ~4× more tokens per turn, so it's no faster than
  the 30B. It also **made up the entire contents of a notes file** without reading it (2/3 runs
  of `persona/does_the_work`) and once gave an empty reply.
- Rule: no quality regression. Revisit when a stronger small model comes out. The eval suite plus
  `speed_bench.py` make that a ~15 minute check.
- [ ] Add a model switch to coco.bat (`MODEL` already exists; document the alternatives).
- [ ] Candidate: **Qwen3.5-9B Q4_K_M** (5.7 GB, all layers on the GPU). Use the official GGUF via `-hf`
      instead of the copy in the openwhispr cache.
      - It's a reasoning model: turn thinking off (`--chat-template-kwargs "{\"enable_thinking\":false}"`)
        or the extra thinking tokens cancel out the speed gain.
      - Benchmark it with `-fa on` and `-fa off` at depth (`llama-bench -d 6000`): the 30B lesson.
      - Its hybrid (DeltaNet) architecture reuses prompt cache through context checkpoints, which
        are on by default in this build. Confirm with the `cache_n` logging that follow-up steps
        hit the cache.
- [ ] Run the full eval suite plus the Gmail ("Quantum Sky") and GitHub repo-list replays on both
      models. **Switch only if the 9B matches the 30B (20/20, no hallucinated repos/emails).**
      If it falls short on a few cases, try prompt/description fixes first. If it's still short,
      stay on the 30B and keep Steps 1–3.

Expected if it passes: on top of Step 2, cold reads ~5× faster, writing ~3× faster
(500-token reply: ~30 s → ~10 s).

### Step 5: Small server tweaks (only if staying on the 30B)
Measure each one with `speed_bench.py` and the evals, and keep only the ones that help:
- [ ] ~~`-ctk q8_0 -ctv q8_0`~~ Not possible: llama.cpp quantizes the V cache only with flash
      attention, which is off (see Status). K-only q8_0 would free ~0.4 GB, about one expert layer: a few %.
- [x] `-t 8`: already the default (the server log shows `n_threads = 8`, the physical cores).
- [x] Trim tool descriptions. Done once per-message tool loading made each group load re-read the
      conversation (see Step 6).

### Step 6: Smaller tool groups and a background startup check (2026-11-21)
- [x] GitHub tool schemas cut from 12,972 to 4,403 characters (~2,100 fewer tokens to re-read when
      the group loads). Pagination, sorting and field selectors are hidden. List sizes (10) and
      returned fields are fixed by the host, which also shrinks results (`full_name` dropped too).
      The host now strips vendor `x-...` keys from every schema. All tools together: 20,400 → 11,900 characters.
- [x] The startup check runs in the background while you type. The first message waits for it,
      so the cache warming still applies.
- Result (`speed_bench.py --personal`): GitHub turn 63.4 s → 41.0 s; 7-turn total 102.5 s → 81.1 s.
  Repo answers checked against the real repo list: no made-up names.
- Considered and rejected: `--cache-reuse`. It would let a group load skip re-reading by shifting the
  cached conversation, but those cached tokens were computed without the new tools in front of them.
  That's an approximation, and the rule here is no quality loss.

## Round 2 (2026-12-02): time until she starts answering

Goal: her response **starts** within 10 s. Plain replies already did (0.3–2 s). The slow ones were
Gmail, GitHub and screen looks. First words in `speed_bench.py --personal --steps`:

| Turn | Before | After |
|---|---|---|
| greeting, memory, follow-up | 1.0–2.6 s | 1.2–2.0 s |
| notes, remember | 3.2–4.5 s | 2.8–5.3 s |
| Gmail search | 15.1 s | **8.2 s** |
| GitHub repos | 28.2 s | 33.2 s (not fixed, see below) |
| Screen look | 9–15 s start + 13–18 s per look, and Coco at half speed for 5 min after | ~24–28 s per look on a real screen, no start wait; "Let me look." at once |

What changed:
1. **The vision model runs on the CPU only (`-ngl 0 --no-mmproj-offload`).** While it was loaded it took
   VRAM from Coco's model and **halved her speed** (same bench: 128 s vs 65 s). That was true for
   5 minutes after every look, not just with the preload. `COCO_VISION_GPU=1` brings back the old way.
2. **The vision model is preloaded** when the screen server starts (`--preload`), and it stops after
   30 idle minutes (`COCO_VISION_IDLE_MIN`). Coco's speed with it loaded is unchanged.
3. **Smaller image budget: 320 tokens** (`COCO_VISION_IMAGE_TOKENS`). CPU-only timings: 640 → 18.6 s,
   448 → 13.6 s, 320 → 10.7 s per look, all 6/6 vision evals. The 46 test pictures were described at the
   same length with the same minors flags; only small details were lost. Small text was never its job.
4. **Email and screen tools are loaded from the start** (`"always": true` on a tool group). Loading a
   group mid-conversation changes the top of the prompt, so she re-reads the whole conversation:
   7.4 s for Gmail in the bench, more in a long chat. Those two groups add ~850 tokens, read once at
   startup. Functional evals with them on: **28.7/29**. GitHub tried the same: 27.0/29, because
   she stopped calling `current_time` (0/3) with its 8 tools in view. Reverted.
5. **Shorter Gmail results:** 5 emails by default, the sender's name only, short dates, 140-character
   snippets (2,139 → ~500 tokens read).
6. **GitHub lists 15 repositories, not 30** (1,224 → 959 tokens).
7. **Voice:** Smart Turn v3 (`speech/turn.py`, `models/turn/`, ~70 ms on the CPU) hears whether you
   finished your sentence. A finished command now goes after 0.4 s of quiet instead of 0.9 s. An
   unfinished one waits 1.2 s more, and the "ends on for/to/the" check still applies. Verified on
   synthetic speech: 0.96–0.99 for finished sentences, 0.01–0.10 for trailing off.

Checked and **not** changed:
- **Server flags (`llama-bench`, 4k depth):** the current split (`--fit`, 38 layers' experts on the CPU)
  is the fastest, at ~220 t/s reading and ~17 t/s writing. More experts on the GPU overflow the 8 GB
  and drop reading to 54–70 t/s. Batch size 1024 and 6–16 threads made no difference.

8. **"One sec" for slow tools.** When she calls a screen look, GitHub, the web or a docs server, a short line
   ("Let me look.", "One sec.", "Hang on, checking.") is shown and spoken right away. It's said once
   per turn, and not when she already said something before the call. It never enters her reply or
   the history (`agent.waiting_line`). Gmail starts in ~8 s, so it gets none.

**Correction (same day): real screenshots are slower than the vision evals.** The evals' images are small, so
they measured ~11 s. A full screen on the CPU takes ~24–28 s: ~7 s to read the image, then ~20 s to write
a ~100-token answer at 4.8 tokens/s. Putting just the image encoder on the GPU saved ~3 s, but it spilled
Coco's model into shared memory (+0.6 GB), so it stays on the CPU. What would make looks faster: a smaller
vision model (Qwen3-VL-4B or 2B: 2–4× faster writing on the CPU, needs the vision and picture evals), or
shorter answers.

Two bugs found in live use and fixed:
- **She answered "what do you see?" without looking**, four times ("the screen's dark, cursor blinking").
  The look-first guard now also catches "what do you see", "what am I looking at" and "the entire
  screen".
- **The vision model once died mid-request**, silently, with Coco's model also in RAM. The look failed with
  "ConnectionError". Now it's started again and the look is retried once.

Still slow to *finish*: **GitHub (33 s).** Its tools load mid-conversation, and the re-read (20 s in the
bench) can only be avoided by loading them up front, which hurt tool choice. With the line above, her
response still starts at once.

## Round 3 (2026-12-18): the minute-long waits on Qwen4

Her logs (Dec 16–17) showed writing at a steady 13–17 t/s and short replies starting in under a second. The
long waits were all re-reads at ~110 t/s:

| Wait | Cause |
|---|---|
| 178 s | Idle 49 min: the server slept (`--sleep-idle-seconds 1800`) and forgot the 14k-token chat |
| 100–110 s | A tool group (jobs, coding, GitHub) loaded mid-chat: the tool list sits at the very top of Qwen4's template, above her instructions, so the whole chat was read again |
| ~80 s | Web pages: up to 8,000 characters (~2k tokens) each, several per research turn |

What changed:
1. **Late tools** (`chat_templates/qwen4-coco.jinja`, `agent.with_tool_notices`). The server runs Qwen4's own
   template with one change: given `header_tools`, it lists only those at the top. A loaded group's tools are
   still sent with every call (the server needs them to read her calls), but she sees them as a system
   message where the group loaded, in the same format. Everything before that stays cached, so `load_tools`
   now offers every group all the time (its description can't change either). The agent checks the server's
   template for `header_tools` and falls back to the old way without it.
2. **Her place saved across sleep** (`--slot-save-path`, `agent.quiet_save`/`wake_cache`). After 3 quiet
   minutes the server's slot is saved to `%LOCALAPPDATA%\coco\slots`; before a turn, if the server slept, it's
   loaded back. The file is ~110 KB per token (605 MB at 5.5k tokens, saved in 1.35 s), which is why it's
   not saved after every reply (a quick next message would wait behind it) and not in the repo (OneDrive
   would upload it). llama-server won't start if that folder is missing, so coco.bat and the app create it.
3. **Web pages cut to what matters** (`page_focus.py`, `"focus_chars": 3500` on `read_web_page`). The page is
   fetched up to 100,000 characters, link addresses are dropped (the text stays), and it's cut to its title,
   its first real paragraph and the paragraphs that best match her question and searches, in page order.
   Menus count for little. On a real Wikipedia article the old 8,000-character cut was all menus and
   language links; now the answer is in (Eiffel Tower: "330 metres... broadcasting aerial").

Measured on her model (`live_speed.py`-style check, 5.5k-token chat):

| | Before | After |
|---|---|---|
| A tool group loads mid-chat | full re-read (~52 s here) | **3.8 s**; the call to the new tool parsed fine |
| First reply after the server slept | **59.6 s** | **5.1 s** (+6.8 s to wake and load the slot) |

Evals (temperature 0.9): the coding-tool cases, where a group loads mid-chat, scored 12/12 with late tools and
12/12 without. The web cases scored 11/12, and the miss (`web/search_when_needed` looping after reading the right page) was
chance: 5/5 trimmed vs 5/5 with the old 8,000-character pages, at **28.4 s vs 41.1 s per turn**.

Checked and **not** changed:
- **MTP speculative decoding** (`-md mtp-Qwen4-35B-A3B-Q4_K.gguf --spec-type draft-mtp`, unsloth's separate head;
  the Heretic GGUF has none built in): at her temperature (0.9) the head was right 56% of the time with 1 draft
  token and 35% with 2, so writing went 13.4 → 12.8 / 11.3 t/s, and reading 9k tokens slowed 113 → 91 t/s.
  It only won on repetitive text (98% accepted, 17–19 t/s). Each extra drafted token makes the CPU read more
  experts, which is why it helps GPU-only setups (1.4–1.7×) and not this one.
- **`--moe-cache-mib`** (llama.cpp's new GPU cache for experts kept in RAM): much slower here. Writing fell from
  15.6–16.4 to 3.1–3.5 t/s at 512 MiB, 8.5–9.4 at 1 GiB and 9.3–10.6 at 1.5 GiB. Cache misses upload experts over PCIe.
- **More expert layers on the GPU** (`--n-cpu-moe` 37 / 35): writing 15.6–18.0 and 17.0–17.7 t/s vs 15.3–16.9,
  within noise, for 1.5–2.4 GB more VRAM (shared with her 3D avatar). Not worth it.
- **Ollama:** it runs llama.cpp underneath, AMD's ROCm doesn't support the RX 5700 XT, so it would be the same
  Vulkan path without the flags measured here.
- **70B models "on scraps"** (2-bit quants, layer streaming, big-RAM CPU boxes): they make a big model *fit*,
  at ~1–2 t/s. A 70B at Q4 is ~40 GB, more than 32 GB RAM + 8 GB VRAM. Writing speed here is bound by RAM
  bandwidth (~25–30 t/s ceiling for 3B active parameters), so no software change gets anywhere near 1000×.
- **The one big lever is hardware:** a 24 GB card (used RTX 3090, ~$1,400–1,650 in late 2026) holds this whole
  model (UD-IQ4_XS). Reported there: ~120 t/s writing (~180 with MTP) and ~3,000 t/s reading, vs 16 and ~120 here.

## Not doing (and why)
- **Speculative decoding / MTP:** reported to give no gain, or to slow things down, for MoE
  models with experts in system RAM. It also costs VRAM we don't have.
- **Bigger `-ub`/`-b`:** +15% prompt speed at most in the benchmarks, at the cost of VRAM taken from experts.
- **Pruning old tool results from history:** it changes the prompt prefix, which causes exactly the
  full re-read we're trying to avoid. Only worth it if conversations start hitting the 16k context.
- **Lower-bit quants (Q3/IQ3) of the 30B:** still don't fit in 8 GB, and they risk quality for a modest gain.

## Sources
- [MoE CPU+GPU offload guide (batch size and op offload)](https://huggingface.co/blog/Doctor-Shotgun/llamacpp-moe-offload-guide)
- [llama.cpp speculative decoding docs](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/docs/speculative.md)
- [Speculative decoding on a Gemma 4 MoE: no gain](https://dev.to/defilan/i-tested-speculative-decoding-on-my-home-gpu-cluster-heres-why-it-didnt-help-3ej6)
- [MTP in llama.cpp: mixed results on the 35B MoE](https://bayesiansapien.github.io/cere-bro/inference-efficiency/2026-05-17-mtp-llama-cpp-merge-strix-halo-benchmarks)
- [Qwen 3.6 MTP vs standard on a 16 GB GPU](https://www.glukhov.org/llm-performance/benchmarks/comparing-qwen-3-6-mtp-vs-standard/)
- [Hybrid-model prompt reprocessing and checkpoints (llama.cpp #20697)](https://github.com/ggml-org/llama.cpp/issues/20697)
- [Prompt cache in RAM, `--cache-ram` (llama.cpp PR #16391)](https://github.com/ggml-org/llama.cpp/pull/16391)
- [Qwen3.5-9B model card](https://huggingface.co/Qwen/Qwen3.5-9B)
- [Qwen3.5 small models summary (BFCL-V4 / TAU2 scores)](https://rits.shanghai.nyu.edu/ai/qwen-3-5-small-models-9b-parameters-that-beat-120b/)
- [llama.cpp MoE offload: --n-cpu-moe vs the new expert cache](https://www.developersdigest.tech/blog/llama-cpp-moe-offload-n-cpu-moe-vs-moe-cache-2026)
- [ollama-rdna1: Ollama for RX 5700-class cards (Vulkan, no ROCm)](https://github.com/myusername68/ollama-rdna1)
- [Qwen4-35B-A3B MTP: flags and numbers on a 3090, 5090 laptop and Strix Halo](https://github.com/sudoingX/qwen4-35b-mtp)
- [Qwen4-35B-A3B at 30 t/s on an 8 GB card (CUDA, MTP n-max 1)](https://dev.to/8gblab/qwen4-35b-a3b-hits-3043-toks-on-8gb-vram-speculative-decoding-acceptance-rate-decided-it-1515)
- [unsloth Qwen4-35B-A3B MTP heads](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/tree/main/MTP)
- [Used RTX 3090 prices, late 2026](https://openclawdc.com/gear/rtx-3090/)
- [Run 70B LLMs on consumer GPUs (VRAM and quantization)](https://blog.easecloud.io/ai-cloud/run-70b-models-on-consumer-gpus/)
