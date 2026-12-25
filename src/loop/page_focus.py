"""Cut a long web page down to the parts that matter for the question.

Every token of a tool result is read by her model at ~110 tokens/s, so a page returned whole (8,000
characters, ~2,000 tokens) costs ~18 s before she can answer, and a research turn reads several. Worse, the
start of a page is often only menus: a Wikipedia article's first 25,000 characters are navigation and
language links, so the old cut at 8,000 gave her none of the article.

So: link addresses are dropped (the link text stays), then the page is cut to its title, its first real
paragraph, and the paragraphs that share the most words with what she was asked and searched for, in page
order. Lists of short links (menus) count for little. Plain word overlap, weighted so a word that appears all
over the page counts less than a rare one. No model call: it has to be much faster than the reading it saves.
"""
import math
import re

WORD = re.compile(r"[a-z0-9][a-z0-9.+#-]*[a-z0-9+#]|[a-z0-9]", re.IGNORECASE)
STOP = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could", "did", "do", "does",
    "for", "from", "had", "has", "have", "how", "i", "if", "in", "into", "is", "it", "its", "me", "my", "no",
    "not", "of", "on", "or", "our", "she", "so", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "to", "was", "we", "were", "what", "when", "where", "which", "who", "why",
    "will", "with", "would", "you", "your", "about", "after", "all", "also", "any", "just", "more", "most",
    "new", "other", "out", "over", "some", "such", "only", "up", "use", "used", "using", "via", "get", "got",
    "make", "like", "one", "two", "way",
}
IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
LINK = re.compile(r"\[([^\]]*)\]\((?:[^()\s]|\([^()]*\))*(?:\s+\"[^\"]*\")?\)")
CHUNK = 600        ## Paragraphs are merged up to about this size before scoring


def clean(text: str) -> str:
    """Markdown links and images without their addresses, and no runs of blank lines."""
    text = IMAGE.sub(lambda m: m[1], text)
    text = LINK.sub(lambda m: m[1], text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def words(text: str) -> list[str]:
    return [w.lower().strip(".-") for w in WORD.findall(text)]


def terms(text: str) -> set[str]:
    return {w for w in words(text) if len(w) > 1 and w not in STOP}


def prose(chunk: str) -> float:
    """1 for running text, down to ~0.1 for a list of short items (menus, link lists, tables of contents)."""
    lines = [ln for ln in chunk.splitlines() if ln.strip()]
    if not lines:
        return 0.0
    long_share = sum(len(ln) for ln in lines if len(ln) >= 80) / max(1, sum(len(ln) for ln in lines))
    return 0.1 + 0.9 * long_share


def chunks(text: str) -> list[str]:
    """Paragraphs, merged with their neighbours until about CHUNK characters, so a heading stays with its text."""
    out, cur = [], ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        while len(para) > CHUNK * 2:  ## One huge paragraph (no blank lines): split at a line or sentence end
            cut = max(para.rfind("\n", 0, CHUNK * 2), para.rfind(". ", 0, CHUNK * 2))
            cut = cut + 1 if cut > CHUNK // 2 else CHUNK * 2
            if cur:
                out.append(cur)
                cur = ""
            out.append(para[:cut].strip())
            para = para[cut:].strip()
        if cur and len(cur) + len(para) > CHUNK:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        out.append(cur)
    return out


def focus(text: str, question: str, budget: int) -> str:
    """The page without link addresses, cut to about budget characters: its title, its first real paragraph
    and the best-matching parts, in page order."""
    text = clean(text)
    if len(text) <= budget:
        return text
    parts = chunks(text)
    want = terms(question)
    if not want or not parts:
        return text[:budget] + f"\n[...page cut off at {budget} of {len(text):,} characters...]"

    ## Always kept: the page's main heading (just that line: menus often share its paragraph) and its first
    ## paragraph of running text
    keep = set()
    title = re.search(r"^# \S.*$", text, re.MULTILINE)
    title = title[0][:200] if title else ""
    room = budget - len(title)
    first = next((i for i, p in enumerate(parts) if prose(p) > 0.6 and len(p) > 200), None)
    if first is not None and len(parts[first]) <= room // 3:
        keep.add(first)
        room -= len(parts[first]) + 7

    ## A word found in many chunks says little about which chunk answers the question
    seen = [terms(p) for p in parts]
    weight = {w: math.log(1 + len(parts) / (1 + sum(w in s for s in seen))) for w in want}
    scores = [sum(weight[w] for w in want & s) * prose(p) for s, p in zip(seen, parts)]
    for i in sorted(range(len(parts)), key=lambda i: -scores[i]):
        if scores[i] <= 0 or room <= 0:
            break
        if i not in keep and len(parts[i]) <= room:
            keep.add(i)
            room -= len(parts[i]) + 7
    if not any(scores[i] > 0 for i in keep):  ## Nothing matched: the start of the page, as a plain cut would give
        return text[:budget] + f"\n[...page cut off at {budget} of {len(text):,} characters...]"

    out, last = [title] if title and not any(title in parts[i] for i in keep) else [], -1
    for i in sorted(keep):
        out.append(parts[i] if i == last + 1 else "[...]\n" + parts[i])
        last = i
    if last < len(parts) - 1:
        out.append("[...]")
    shown = sum(len(p) for p in out)
    return ("\n\n".join(out) + f"\n[Long page: kept its title, its first paragraph and the parts that match the "
                               f"question ({shown:,} of {len(text):,} characters, without link addresses).]")
