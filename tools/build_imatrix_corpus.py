"""
Build a sanitized plain-text calibration corpus (calibration.txt) for llama-imatrix
on Kaggle or locally, tailored to Coco's actual workload:
  - MCP tool schemas (from src/loop/mcp_servers.json)
  - Persona & voice examples (from src/loop/coco_examples.md)
  - Sanitized real conversation turns & tool calls (from logs/*.jsonl)
  - Representative Python/JS code slices (from src/loop/)

Usage:
    python tools/build_imatrix_corpus.py
    python tools/build_imatrix_corpus.py --out models/imatrix/calibration.txt --max-code-kb 400
    python tools/build_imatrix_corpus.py --no-logs   ## omit logs/*.jsonl entirely
"""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

## Redact personal/secret patterns before the file leaves this machine (e.g. Kaggle upload)
_RE_USER_PATH = re.compile(r"([A-Za-z]:\\Users\\)[^\\/\s\"']+", re.IGNORECASE)
_RE_UNIX_HOME = re.compile(r"(/home/)[^/\s\"']+")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_TOKEN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{20,}|xox[baprs]-[A-Za-z0-9-]{16,})\b"
)
_RE_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE)
_RE_QUERY_KEY = re.compile(r"([?&](?:api[_-]?key|token|key|secret|sig)=)[^&\s\"']+", re.IGNORECASE)


def sanitize(text: str) -> str:
    text = _RE_USER_PATH.sub(r"\1user", text)
    text = _RE_UNIX_HOME.sub(r"\1user", text)
    text = _RE_EMAIL.sub("[email]", text)
    text = _RE_TOKEN.sub("[token]", text)
    text = _RE_BEARER.sub(r"\1[token]", text)
    text = _RE_QUERY_KEY.sub(r"\1[redacted]", text)
    return text


def build_tool_schemas(root: Path) -> str:
    cfg_path = root / "src" / "loop" / "mcp_servers.json"
    if not cfg_path.exists():
        return ""
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    parts: list[str] = ["<|im_start|>system", "Available tools (JSON schemas):"]
    for srv_name, srv in data.get("servers", {}).items():
        tools = srv.get("tools", {})
        if not tools:
            continue
        parts.append(f"\n# Server: {srv_name}")
        for raw_name, meta in tools.items():
            exposed = meta.get("name", raw_name)
            entry = {
                "name": exposed,
                "description": meta.get("description", ""),
                "arg_descriptions": meta.get("arg_descriptions", {}),
            }
            parts.append(f"<tools>\n{json.dumps(entry, ensure_ascii=False)}\n</tools>")
    parts.append("<|im_end|>\n")
    return sanitize("\n".join(parts))


def build_examples(root: Path) -> str:
    path = root / "src" / "loop" / "coco_examples.md"
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return ""
    return sanitize(f"# Coco persona & voice examples\n{text}\n")


def build_persona(root: Path) -> str:
    path = root / "src" / "loop" / "persona.md"
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return ""
    return sanitize(f"# Coco system persona\n{text}\n")


def build_logs(root: Path, max_turns: int = 400) -> tuple[str, int]:
    log_dir = root / "logs"
    if not log_dir.is_dir():
        return "", 0
    chunks: list[str] = []
    kept = 0
    for log_file in sorted(log_dir.glob("*.jsonl")):
        for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if kept >= max_turns:
                break
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            user_text = str(rec.get("input") or "").strip()
            out_text = str(rec.get("output") or "").strip()
            if not user_text and not out_text:
                continue

            block = ["<|im_start|>user", sanitize(user_text), "<|im_end|>"]
            for tc in rec.get("tool_calls") or []:
                name = str(tc.get("name") or "")
                args = str(tc.get("args") or "")
                res = str(tc.get("result") or "")
                if args.startswith("[not logged"):
                    args = "{}"
                if res.startswith("[not logged"):
                    res = ""
                block.append("<|im_start|>assistant")
                block.append(f'<tool_call>\n{{"name": {json.dumps(name)}, "arguments": {sanitize(args)}}}\n</tool_call>')
                block.append("<|im_end|>")
                if res:
                    block.append("<|im_start|>user")
                    block.append(f"<tool_response>\n{sanitize(res[:800])}\n</tool_response>")
                    block.append("<|im_end|>")
            if out_text:
                block.append("<|im_start|>assistant")
                block.append(sanitize(out_text))
                block.append("<|im_end|>")
            chunks.append("\n".join(block))
            kept += 1
    return "\n\n".join(chunks), kept


def build_code_slice(root: Path, max_bytes: int) -> str:
    if max_bytes <= 0:
        return ""
    candidates: list[Path] = []
    loop = root / "src" / "loop"
    for pattern in ("*.py", "servers/*.py", "ui/*.js"):
        candidates.extend(sorted(loop.glob(pattern)))
    parts: list[str] = []
    total = 0
    for path in candidates:
        if total >= max_bytes:
            break
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        snippet = text[: min(len(text), max_bytes - total, 16000)]
        block = f"\n# File: {rel}\n{sanitize(snippet)}\n"
        parts.append(block)
        total += len(block.encode("utf-8"))
    return "".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--out", type=Path, default=Path("models/imatrix/calibration.txt"))
    parser.add_argument("--no-logs", action="store_true", help="Do not include logs/*.jsonl")
    parser.add_argument("--max-turns", type=int, default=400, help="Max turns from logs/*.jsonl")
    parser.add_argument("--max-code-kb", type=int, default=90, help="Max KB of repo Python/JS code")
    args = parser.parse_args()

    sections: list[tuple[str, str]] = [
        ("tool_schemas", build_tool_schemas(ROOT)),
        ("persona", build_persona(ROOT)),
        ("examples", build_examples(ROOT)),
    ]
    log_turns = 0
    if not args.no_logs:
        log_text, log_turns = build_logs(ROOT, max_turns=args.max_turns)
        sections.append(("logs", log_text))
    code_text = build_code_slice(ROOT, max_bytes=max(0, args.max_code_kb) * 1024)
    if code_text:
        sections.append(("code", code_text))

    body = "\n\n".join(text for _name, text in sections if text.strip())
    out_path = args.out if args.out.is_absolute() else ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(body, encoding="utf-8")

    total_chars = max(len(body), 1)
    est_tokens = total_chars // 4
    print(f"Wrote {out_path} ({total_chars:,} chars, ~{est_tokens:,} est tokens, {log_turns} log turns)")
    for name, text in sections:
        pct = (len(text) / total_chars) * 100.0
        print(f"  {name:14s}: {len(text):8,} chars ({pct:4.1f}%)")
    print("\nReview the file before uploading to Kaggle to confirm nothing private remains.")


if __name__ == "__main__":
    main()
