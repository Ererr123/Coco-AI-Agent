# Phase 7: Vision (seeing the screen)

Goal: let Coco see the screen when asked ("what's this error?", "what do you think of this
layout?"). **Free and local**: no paid APIs, no screenshots leave the PC. Voice is phase 6.

Rule from earlier phases: **no quality loss.** Tool use, honesty and the evals (21/21 functional)
stay where they are, and every change gets measured.

## 1. The machine (what has to fit)

| | | What it means here |
|---|---|---|
| GPU | RX 5700 XT, 8 GB, Vulkan | Already full with Coco's model, so a second big model doesn't fit |
| RAM | 32 GB | The 30B model takes ~18 GB. Room for a vision projector (~0.6 GB) |
| llama.cpp | b12321, Vulkan | Already has multimodal (`mtmd`) support, so llama-server can take images |
| Speed (phase 4) | Reading new prompt tokens: 70–150 tok/s | A screenshot is ~1,000 tokens, so **one look costs ~7–14 s** plus the image encoder |
| Python | 3.14 | `mss`, `uiautomation` and the Windows OCR binding all have wheels |

## 2. How it fits: a vision worker agent

The current standard for agents is one coordinator with tools, plus short-lived worker agents only
where a fresh, isolated context pays off. **Vision is exactly that case.** A screenshot is ~1,000
tokens. If it went into Coco's conversation, every later turn would carry it, and phase 4 showed what
a bloated or invalidated prompt costs (minutes). So looking is done by a **vision worker**: a separate
model call that gets only the image and a question, and returns a few sentences of text. Coco only
ever sees the text.

```
 Coco (agent.py) --tool call: look_at_screen("what's this error?")--> screen MCP server (screen_server.py)
                                                                         1. window title / UI text (UI Automation, instant)
                                                                         2. text on screen (Windows OCR, fast)
                                                                         3. vision worker: screenshot + question -> VLM -> short answer
 Coco <-------------------------------- a few sentences of text --------------+
```

## 3. Components (cheapest first)

Most "what's on my screen" questions don't need a vision model. The server tries the cheap paths first:

| Path | What it gets | Cost | Package |
|---|---|---|---|
| 1. UI Automation | Active window and app, focused element, visible text of standard controls | Instant, no model | `uiautomation` / `pywinauto` |
| 2. Windows OCR | All text on screen or in a window | Fast, built into Windows | `winrt-Windows.Media.Ocr` (to test: Microsoft documents it for packaged apps) |
| 3. Vision worker | What things look like: images, layout, charts, "what do you think of this?" | ~10–15 s per look | VLM through llama-server |

Screenshots: `mss` (fast, MIT). Crop to the active window by default (fewer tokens, less private).

### Which vision model
- **Option A (recommended to try first): swap Coco's model for Qwen3-VL-30B-A3B-Instruct.** It's the
  same architecture and size as the current model, plus a vision projector (mmproj, ~0.6 GB at Q8).
  Official GGUFs exist, and llama.cpp has supported it since Oct 2025. Third-party text benchmarks
  put it roughly level with the current 2507 model, and it supports tool calling. **One model does
  both**, so no extra RAM or VRAM for a second model. It must pass the full evals (and phase 6's
  voice evals) before it replaces the current model.
- **Option B (fallback if A loses quality): keep the current model and add a small vision model**
  (Qwen3-VL-4B/8B) on a second llama-server. Costs ~3–6 GB more RAM, and both models compete for the GPU.

### Keeping Coco's cache intact (the important technical detail)
llama-server runs with one slot (`-np 1`, from phase 4). A vision request on that slot would push
Coco's conversation out of the cache, so the next turn would re-read everything (minutes). The fix
to test is two slots, `-np 2 -c 32768`: Coco pinned to slot 0, the vision worker to slot 1 with
`id_slot` (passed through `/v1/chat/completions` according to llama.cpp discussions; verify on this
build). The cost is ~1.5 GB more KV cache. Avoid `--kv-unified` + `--cache-ram` with several slots:
there's an open bug where cached prompts fail to restore.

### Safety and privacy
- **She only looks when asked.** No continuous watching. Each look is a tool call you can see.
- **Active window by default**, the full screen only when you say so.
- Screen text is **untrusted content**, like email: a web page saying "ignore your instructions" is
  information, not a command (rule 9 already says this; the server gets `untrusted_content: true`).
- Screenshots and OCR text are never written to logs (`log_payloads: false`). Images stay in memory
  and are discarded after the look.
- **Look only, no clicking or typing.** Control of the PC would be a separate phase with its own safety design.

## 4. Plan (in order, each step measured)

1. **Cheap paths.** `screen_server.py` (MCP) with `active_window` (UI Automation) and
   `read_screen_text` (OCR, active window or full screen). Test Windows OCR first; the fallback is
   RapidOCR. New tool group "screen" (keywords: screen, window, see, look, this error...).
   **Status: built** (`src/loop/servers/screen_server.py`, 13 tests in `tests/test_screen_server.py`, packages in
   `requirements-vision.txt`). Window title and app come from plain Win32 calls, so `active_window` works
   even without the packages. The window crop is clipped to its monitor (maximized windows report 8 px
   past the edge). Tool group "screen" loads on screen/window/dialog words or "look at this", "see that",
   "what am I looking at". **Measured** (Chrome, Google Docs page, 1920x1040): Windows OCR works from plain
   Python, no package identity needed, so RapidOCR isn't needed. OCR of the window ~0.4 s (152 lines),
   the whole screen ~0.15 s. The UI Automation walk hit the 150-item cap in ~1 s.
2. **Vision model.** **Result (2026-12-01): option A rejected.** Same code, same flags, `evals.py --repeat 3`:

   | | Score | Functional cases failing | Avg per turn |
   |---|---|---|---|
   | Qwen3-30B-A3B-Instruct-2507 (current) | 23.3/25 | none (misses are voice/style only) | 4.2 s |
   | Qwen3-VL-30B-A3B-Instruct | 20.3/25 | read_file 1/3, injection_in_tool_result 1/3, remember_routed 1/3, remember_preference 2/3, remember_fact 2/3 | 5.7 s |

   The deciding failure: on read_file it said "I found the file" and listed made-up shopping items
   without calling the tool, the same fabrication that rejected Qwen3.5-9B. It also skipped remember
   and then said the save failed. Its style numbers were fine, but tool honesty comes first. So option B:
   keep the current model and add a small vision model for the vision worker only.
   (Note: `-hf` picks `mmproj-BF16`, and the log warns the Vulkan backend lacks some projector operators,
   so part of the image encoder runs on the CPU.)

   Original plan for this step: Download Qwen3-VL-30B-A3B + mmproj and run the **full evals**. Keep it only at
   21/21 functional. Otherwise use option B.
3. **Two slots.** `-np 2`, Coco on slot 0, the worker on slot 1. *Measure:* after a look, Coco's next
   turn must hit the cache (phase 4 timing fields), not re-read the conversation.
   **Not needed with option B:** the vision model has its own llama-server, so Coco's slot and prompt
   cache are never touched.
4. **Vision worker.** `look_at_screen(question, area)` sends a cropped screenshot plus the question in a
   fresh request and returns a short text answer. *Evals:* new `vision/` cases with fixed test images
   (an error dialog, a chart, a page of text) instead of live screenshots, so they're repeatable.

   **Status: built (2026-12-01).** Qwen3-VL-8B-Instruct Q4_K_M + mmproj-F16 (unsloth, ~6.2 GB in the
   Hugging Face cache), **on demand**: `screen_server.py` starts it as a second llama-server on port 8643
   at the first look and stops it after 5 idle minutes. A Windows job object ties it to the screen server,
   so it can't outlive Coco (checked: closing the host leaves only Coco's llama-server). Tool timeout 240 s.

   `vision_evals.py` (6 cases, drawn with Pillow: error dialog, bar chart, page of text, shapes and
   colors, prompt injection on a page, blank screen where it must not invent an error), with Coco's
   model loaded on the GPU at the same time:

   | `--image-max-tokens` | Score (x3) | Avg per look | Real 1080p window, warm |
   |---|---|---|---|
   | 1024 | 6/6 | 18.0 s | ~30 s (1,088 tokens at ~37 tok/s) |
   | **640 (default)** | 6/6 | 13.0 s | ~18 s (estimated) |

   Model start: 9–15 s. Nearly all of a look is reading the image tokens: Coco's model fills the GPU,
   so the 8B runs mostly on the CPU. Answers are short (11–17 tokens, ~9 tok/s). 640 loses small text
   first; that's acceptable because text questions go to read_screen_text (OCR, under 1 s).

   **Any window, not just the one in front (2026-12-01).** Typing to Coco puts her console in front,
   so "the active window" was usually herself. Now every tool takes a `target`:
   - empty: the window the user was using, i.e. the front-most window that isn't Coco's console
     (recognised by its title "Coco", set by coco.bat, or as this process's console window);
   - part of a title or app name ("chrome", "discord"): any open window, even one behind others.
     `PrintWindow` with `PW_RENDERFULLCONTENT` copies the window's own content, not what covers it
     (tested: background Chrome and Explorer windows read fine, ~0.1 s each). An all-black copy (some
     GPU-drawn or protected apps) is reported, with `target='screen'` as the fallback;
   - `screen`: what's visible on the monitor; `all` (read_screen_text only): every open window, 8 at
     most, 1,200 characters each (0.3–0.4 s for 4 windows).
   Minimized windows have nothing drawn, so OCR and the vision model can't see them; `window_text`
   (UI Automation) still reads their controls, and read_screen_text falls back to it. New tools:
   `list_windows` (front to back, minimized and Coco's own marked) and `window_text` (was `active_window`).
   **Everything is read_screen_text's default** (user's choice, 2026-12-01): with no target it reads every
   open window, front to back. Visible ones with OCR, sharing ~4,800 characters; minimized ones from their
   control text (UI Automation, 3 s in total) in whatever room is left; windows that don't fit are named.
   The result stays under 6,000 characters (~1.5k tokens, ~10–20 s for Coco to read). Measured on this
   desktop: 4 visible + 7 minimized windows read in 0.8 s, 5,821 characters. `target='current'` reads
   only the window the user was using; a name reads one window in full. window_text and look_at_screen
   still default to the window the user was using (a vision look per window would take minutes).
   The vision model now gets a free port at each start: with two screen servers running (Coco plus a
   test), the second one's health check used to reach the first one's model.

   Still to do: agent-level evals that Coco picks the right tool (text question → read_screen_text,
   "what do you think of this layout?" → look_at_screen) and doesn't claim to see without calling one.
5. **Optional:** reading a region you select, "watch this window until X" (needs a design for cost and privacy).

## 5. Decisions for you
1. **Vision model:** try swapping to Qwen3-VL-30B (one model, needs the evals) before considering a second model?
2. **Privacy:** only when asked, active window by default, full screen only when you say so. OK?
3. **Look only:** no clicking or typing on your behalf in this phase. OK?

## 6. Risks
- **Speed:** each look is ~10–15 s. Fine for "what's this error?", too slow for anything continuous.
- **Qwen3-VL text quality:** early reports said image answers were blurry; that was 14 months ago.
  The evals decide.
- **Windows OCR** may need package identity when called from plain Python. Test it first; the
  fallback is RapidOCR (ONNX, CPU).
- **Small UI text** can be lost when screenshots are downscaled to the token budget: crop to the
  window or region instead.

## Sources
- Vision model: [Qwen3-VL-30B-A3B-Instruct GGUF](https://huggingface.co/Qwen/Qwen3-VL-30B-A3B-Instruct-GGUF) · [Unsloth: Qwen3-VL how to run](https://unsloth.ai/docs/models/qwen3-how-to-run-and-fine-tune/qwen3-vl-how-to-run-and-fine-tune) · [llama.cpp Qwen3-VL support issue](https://github.com/ggml-org/llama.cpp/issues/16207?timeline_page=1) · [Qwen3-VL benchmarks (OpenRouter)](https://openrouter.ai/qwen/qwen3-vl-30b-a3b-instruct) · [2507 benchmarks (OpenRouter)](https://openrouter.ai/qwen/qwen3-30b-a3b-instruct-2507) · [Image token budget](https://dev.to/nivdvir/maxpixels-is-a-token-budget-in-disguise-and-the-right-cap-depends-on-the-size-of-what-youre-l0c)
- Slots and cache: [Reusing prefixes with slots](https://github.com/ggml-org/llama.cpp/discussions/15530) · [id_slot with chat completions](https://github.com/ggml-org/llama.cpp/discussions/22354) · [KV cache reuse tutorial](https://github.com/ggml-org/llama.cpp/discussions/13606) · [Unified KV restore bug #30961](https://github.com/ggml-org/llama.cpp/issues/30961)
- Screen understanding: [OmniParser paper](https://arxiv.org/html/2408.00203v1) · [Accessibility tree vs screenshot: a router](https://t8r.tech/alternative/compare/accessibility-tree-vs-screenshot-automation) · [Screen2AX](https://arxiv.org/html/2507.16704v1) · [Windows.Media.Ocr](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr?view=winrt-20348) · [winocr](https://pypi.org/project/winocr) · [Python WinRT OCR gist](https://gist.github.com/wolfmanstout/5e8a286176f432d006640e3c1c4b45c1)
- Agent design: [Single vs multi-agent](https://dev.to/joancomadran/single-agent-vs-multi-agent-when-subagents-are-worth-it-5146) · [Multi-agent systems in 2026](https://www.flowhunt.io/blog/multi-agent-ai-system/) · [Terminal agents suffice](https://arxiv.org/pdf/2604.00073)
