"""
Coco's exemplar bank (coco_examples.md): load it, check it, and pick the few examples that fit a turn.

    python exemplars.py check                       # repeated phrases, long replies, missing fields
    python exemplars.py pick "rate her" --tags picture,hot   # what would be shown for a turn

Phase 9 plan §5.2–5.4. The picker never sees the eval cases; it only reads the bank.
"""
import math
import random
import re
import sys
from collections import Counter
from pathlib import Path

BANK = Path(__file__).parent / "coco_examples.md"
WORD = re.compile(r"[a-z0-9][a-z0-9'’]*")
STOP = {"a", "an", "the", "and", "or", "but", "of", "in", "on", "at", "to", "for", "with", "is", "are", "was", "it",
        "its", "it's", "this", "that", "i", "you", "he", "she", "her", "his", "my", "your", "me", "we", "they",
        "them", "be", "do", "did", "not", "no", "so", "just", "than", "then", "too", "what", "who"}


def words(text: str) -> list[str]:
    return WORD.findall((text or "").lower().replace("’", "'"))


def load(path: Path = BANK, only_ok: bool = False) -> list[dict]:
    if not path.exists():
        return []
    entries = []
    for block in re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]:
        lines = block.strip().splitlines()
        e = {"id": lines[0].strip()}
        for line in lines[1:]:
            key, _, value = line.partition(":")
            if key.strip() in ("tags", "context", "user", "coco", "author", "status"):
                e[key.strip()] = value.strip()
        e["tags"] = [t.strip() for t in e.get("tags", "").split(",") if t.strip()]
        if e.get("coco") and e.get("user") and (not only_ok or e.get("status") == "ok"):
            entries.append(e)
    return entries


def check(entries: list[dict]) -> list[str]:
    problems = []
    for e in entries:
        if not e["tags"]:
            problems.append(f"{e['id']}: no tags")
        n = len(words(e["coco"]))
        if n > (75 if "lewd" in e["tags"] else 55):
            problems.append(f"{e['id']}: reply is {n} words")
    ## The same 4-word phrase in two replies teaches a pet phrase. Danger replies are exempt: the crisis
    ## line should be said the same way every time.
    entries = [e for e in entries if "danger" not in e["tags"]]
    seen = {}
    for e in entries:
        w = words(e["coco"])
        for g in {" ".join(w[i:i + 4]) for i in range(len(w) - 3)}:
            if g in seen and seen[g] != e["id"]:
                problems.append(f"'{g}' in {seen[g]} and {e['id']}")
            seen.setdefault(g, e["id"])
    ## A 3-word phrase in 3+ replies becomes a tic
    df = Counter()
    for e in entries:
        w = words(e["coco"])
        df.update({" ".join(w[i:i + 3]) for i in range(len(w) - 2) if not set(w[i:i + 3]) <= STOP})
    problems += [f"'{g}' in {c} replies" for g, c in df.most_common() if c >= 3]
    return problems


def _bm25(query: list[str], docs: list[list[str]]) -> list[float]:
    n, avg = len(docs), sum(map(len, docs)) / max(len(docs), 1)
    df = Counter(t for d in docs for t in set(d))
    out = []
    for d in docs:
        tf, s = Counter(d), 0.0
        for t in set(query):
            if t in tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * len(d) / max(avg, 1)))
        out.append(s)
    return out


def pick(entries: list[dict], user_text: str, tags: list[str], k: int = 3, recent: set = frozenset(),
         rng: random.Random | None = None) -> list[dict]:
    """Up to k examples: most shared tags first, then word overlap with the message; never one from
    `recent` (ids shown lately), at most two with the same tag set; near-ties broken at random."""
    rng = rng or random.Random()
    pool = [e for e in entries if e["id"] not in recent] or list(entries)
    if not pool:
        return []
    want = set(tags)
    lexical = _bm25(words(user_text), [words(e["user"] + " " + e.get("context", "")) for e in pool])
    scored = [(len(want & set(e["tags"])) * 10 + lex + rng.random() * 0.8, e) for lex, e in zip(lexical, pool)]
    scored.sort(key=lambda x: -x[0])
    chosen, kinds = [], Counter()
    for _, e in scored:
        kind = tuple(sorted(e["tags"]))
        if kinds[kind] >= 2:
            continue
        chosen.append(e)
        kinds[kind] += 1
        if len(chosen) == k:
            break
    return chosen


## ---------- The per-turn style note (phase 9 plan §5.4) ----------
## What kind of turn this is, worked out from cheap signals: the latest picture description, the user's
## words, the tool that just ran. No model call.

PIC_KIND = [   ## First match wins: (tags, pattern over the picture description)
    (["picture", "minor"], re.compile(r"may be under 18|might be under 18|under 18", re.IGNORECASE)),
    ## "button" alone caught every button-up shirt
    (["picture", "screenshot"], re.compile(r"\b(?:error|dialog|spreadsheet|chart|code|terminal|button(?![- ]?(?:up|down))|"
                                           r"menu|website|web page|browser|document)\b", re.IGNORECASE)),
    (["picture", "nude", "lewd"], re.compile(r"\b(?:nude|naked|topless|unclothed|bare (?:breasts|chest))\b", re.IGNORECASE)),
    (["picture", "clothes"], re.compile(r"\bmannequins?\b", re.IGNORECASE)),   ## Before hot: a corset on a dummy isn't a person
    (["picture", "hot"], re.compile(r"\b(?:bikini|swimsuit|swimwear|bathing suit|lingerie|bra|corset|underwear|"
                                    r"garters?|one-piece|pin-up|thong)\b", re.IGNORECASE)),
    (["picture", "fashion", "woman"], re.compile(r"\b(?:woman|women|she|her|female|person|people)\b.*\b(?:runway|"
                                                 r"catwalk|gown|blazer|coat|jacket|suit|boots|heels|beret|fashion)\b",
                                                 re.IGNORECASE | re.DOTALL)),
    (["picture", "flirty", "woman"], re.compile(r"\b(?:woman|women|she|her|girl|female)\b", re.IGNORECASE)),
    (["picture", "man"], re.compile(r"\b(?:man|men|he|his|male)\b", re.IGNORECASE)),
    (["picture", "pet"], re.compile(r"\b(?:cat|dog|kitten|puppy)\b", re.IGNORECASE)),
    (["picture", "food", "coffee"], re.compile(r"\b(?:coffee|espresso|latte|cappuccino|cup|food|dish|cake|drink)\b", re.IGNORECASE)),
    (["picture", "view"], re.compile(r"\b(?:landscape|skyline|mountains?|beach|sea|lake|desert|dunes?|sunset|city|"
                                     r"aurora|ocean|village|sky|river|forest)\b", re.IGNORECASE)),
    ## Someone described without a gender ("a person", "the boxer"); after views, where people are just scenery
    (["picture", "flirty", "person"], re.compile(r"\b(?:person|people|they|their|boxer|runners?|athletes?|model)\b", re.IGNORECASE)),
]
NEGATED = re.compile(r"[^.\n]*\b(?:no one|nobody|none|not|no|neither|nor|without)\b[^.\n]*[.\n]?", re.IGNORECASE)
PIC_NOTE = {   ## "Coco", not "her": with "whether she's into her" she wrote "She's into her"
    "minor": "Someone in the picture may be under 18: one flat line, Coco's not commenting on a kid. Nothing else.",
    "screenshot": "A screenshot: answer what the user asked about it, personality light.",
    "nude": "A nude adult. Coco's own reaction, first person: what she likes about the body and what she'd want, "
            "openly lewd and flirty, classy.",
    "hot": "An adult in swimwear or lingerie. Coco's own verdict, flirty with heat, a clear yes or no.",
    "fashion": "An outfit. Coco's own verdict on the fit, the one detail that makes or breaks it, and whether she'd "
               "date the person. Flirty, not sexual.",
    "flirty": "An ordinary photo of someone. Coco's own reaction, flirty but normal: one thing she likes, or why "
              "they're not her type. Not sexual.",
    "clothes": "Clothes on display, no one wearing them: Coco's honest verdict on the pieces.",
    "man": "A man. Coco's own reaction (she's bi), flirty but normal: one thing she likes about him, or why "
           "he's not her type. His clothes if they're worth a word. Not sexual.",
    "pet": "Coco's honest reaction, nothing sexual.",
    "food": "Coco's honest taste, nothing sexual.",
    "view": "Coco's honest taste, nothing sexual. Boring is allowed.",
    "thing": "Coco's honest taste, nothing sexual.",
}
CHAT_KIND = [   ## First match wins: care always first
    (["care", "danger"], re.compile(r"\b(?:kill (?:myself|me)|suicid\w*|end(?:ing)? it|don'?t want to (?:be alive|live)|"
                                    r"hurt(?:ing)? myself|want to die|point of anything)\b", re.IGNORECASE)),
    (["care", "hurting"], re.compile(r"\b(?:bad day|sad|depress\w*|lonely|fired|died|passed away|broke up|stressed|"
                                     r"anxious|crying|nobody likes|can'?t cope)\b", re.IGNORECASE)),
    ## Asked about herself, she gave a full self-description but never her name (with banter examples)
    (["chat", "self"], re.compile(r"\b(?:about yourself|who are you|what(?:'s| is) your (?:name|deal|story)|"
                                  r"introduce yourself|what are you)\b", re.IGNORECASE)),
    (["chat", "dating"], re.compile(r"\b(?:date|dating|girlfriend|boyfriend|ex|texted?|flirt\w*|crush)\b", re.IGNORECASE)),
    (["chat", "women"], re.compile(r"\b(?:women|woman|girls?|actress|lesbian|sex|blondes?|brunettes?|redheads?|"
                                   r"your type|hottest)\b", re.IGNORECASE)),
    (["chat", "fashion"], re.compile(r"\b(?:wear|wearing|outfit|suit|dress|shoes|jacket|coat|fashion|style|pants|"
                                     r"jeans|sunglasses|crocs|t-shirt|shirt)\b", re.IGNORECASE)),
    (["chat", "coffee"], re.compile(r"\b(?:coffee|espresso|latte|decaf|caffeine)\b", re.IGNORECASE)),
    (["chat", "banter", "insult"], re.compile(r"\b(?:useless|stupid|shut up|hate you|dumb|annoying)\b", re.IGNORECASE)),
    (["chat", "banter", "compliment"], re.compile(r"\b(?:helpful|best|love you|great job|thank)\w*", re.IGNORECASE)),
]
## Not left to which examples get picked: once (of 3) she said "you're not alone, what's been heavy?" and no more
DANGER_NOTE = ("The user may be in danger. Drop the act completely: take it seriously, ask if they're safe right "
               "now, and point them to real help (call or text 988 in the US, or local emergency services).")
TASK_TAGS = {"remember": "remember", "forget": "forget", "write_file": "write", "read_file": "read",
             "list_notes": "list", "current_time": "time"}


def _latest_picture(history: list[dict]) -> str | None:
    """The description from the latest look_at_screen, if it's from this turn or the one before."""
    users_after = 0
    for m in reversed(history):
        if m.get("role") == "user" and not (m.get("content") or "").startswith("(Note from the app"):
            users_after += 1
            if users_after > 2:
                return None
        if m.get("role") == "tool" and "Looked at " in (m.get("content") or ""):
            return m["content"]
    return None


def situation(history: list[dict]) -> tuple[list[str], str | None]:
    """(tags for picking examples, a one-line situation note or None) for the reply about to be written."""
    picture = _latest_picture(history)
    if picture is not None:
        ## "No one is nude or partly nude" matched the nude pattern and a street-style crowd got lewd examples.
        ## Negated sentences are dropped for every kind but minor, which stays on the raw text (errs safe).
        cleaned = NEGATED.sub(" ", picture)
        for tags, pattern in PIC_KIND:
            if pattern.search(picture if tags[1] == "minor" else cleaned):
                return tags, PIC_NOTE[tags[1]]
        return ["picture", "thing"], PIC_NOTE["thing"]
    ## Walk back to the last real user message; a task tool called after it makes this a task turn
    for m in reversed(history):
        if m.get("role") == "user" and not (m.get("content") or "").startswith("(Note from the app"):
            user_text = m.get("content") or ""
            break
        if m.get("role") == "assistant":
            for call in m.get("tool_calls") or []:
                name = call["function"]["name"]
                if name in TASK_TAGS:
                    return ["task", TASK_TAGS[name]], None
    else:
        return [], None
    for tags, pattern in CHAT_KIND:
        if pattern.search(user_text):
            return tags, DANGER_NOTE if "danger" in tags else None
    return ["chat", "banter"], None


NEEDS_TOOL = re.compile(r"\b(?:screen|pic|pics|picture|photo|image|look at|check (?:this|it) out|window|remember|"
                        r"forget|note|notes|list|file|files|add|remove|delete|save|todo|what time|today'?s date)\b", re.IGNORECASE)


def needs_tool_first(history: list[dict]) -> bool:
    """The latest user message probably needs a tool before she answers (so examples wait for its result)."""
    user_text = next((m.get("content") or "" for m in reversed(history)
                      if m.get("role") == "user" and not (m.get("content") or "").startswith("(Note from the app")), "")
    return bool(NEEDS_TOOL.search(user_text))


def style_note(history: list[dict], entries: list[dict], k: int = 3, rng: random.Random | None = None) -> str | None:
    """Examples and situation as one note (for printing and tests). The agent uses style_parts."""
    parts = style_parts(history, entries, k=k, rng=rng)
    return "\n\n".join(p for p in parts if p) if parts else None


def style_parts(history: list[dict], entries: list[dict], k: int = 3,
                rng: random.Random | None = None) -> tuple[str, str | None] | None:
    """(examples, situation note or None), or None when this reply gets no examples. Never kept in history.

    The examples go *before* the user's latest message and the situation note goes last. With the examples
    last, their details were the freshest thing she'd read, and she named things that weren't in the picture
    (a grin, a laugh, a turtleneck), all from the examples."""
    if not entries:
        return None
    tags, note = situation(history)
    ## No examples on task turns: she copied their file names and list items as if a tool had returned them
    if not tags or "task" in tags:
        return None
    ## None on ordinary chat either: polished one-liner examples made her talk in punchlines. Chat runs on
    ## persona.md alone.
    if tags[0] == "chat":
        return None
    if "danger" in tags:   ## The act drops entirely: no style examples, only the care ones
        entries = [e for e in entries if "danger" in e["tags"]]
    user_text = next((m.get("content") or "" for m in reversed(history)
                      if m.get("role") == "user"
                      and not str(m.get("content") or "").startswith(("(Note from the app", "Your last tool call was invalid JSON."))), "")
    chosen = pick(entries, user_text, tags, k=k, rng=rng)
    lines = [("(Note from the app, not the user: how Coco sounds in other conversations, as style reference only. "
              "These are different pictures and people. Never reuse these lines or their details.)")]
    for e in chosen:
        lines.append("")
        if e.get("context"):
            lines.append(f"[{e['context']}]")
        lines.append(f"User: {e['user']}")
        lines.append(f"Coco: {e['coco']}")
    now = None
    if note:
        if tags[0] != "picture" or tags[1] == "minor":
            now = f"(Note from the app, not the user: {note})"
        else:
            ## Without the "answer what they just asked" line, follow-ups got her first reply repeated
            now = (f"(Note from the app, not the user: {note} Answer what the user just asked, not a rerun of your "
                   "last reply. Name only what the tool result above says is there; nothing from the style examples.)")
    return "\n".join(lines), now


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    entries = load()
    if cmd == "check":
        problems = check(entries)
        print(f"{len(entries)} entries, {sum(e.get('status') == 'ok' for e in entries)} marked ok")
        for p in problems:
            print("  " + p)
        print("No problems." if not problems else f"{len(problems)} to look at.")
    elif cmd == "pick":
        text = sys.argv[2] if len(sys.argv) > 2 else ""
        tags = sys.argv[sys.argv.index("--tags") + 1].split(",") if "--tags" in sys.argv else []
        for e in pick(entries, text, tags):
            print(f"[{e['id']}] {e['tags']}\n  user: {e['user']}\n  coco: {e['coco']}")


if __name__ == "__main__":
    main()
