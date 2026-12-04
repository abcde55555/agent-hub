#!/usr/bin/env python3
"""Normalize and group sanitizer/signal crash logs without executing targets."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path


SANITIZER_RE = re.compile(
    r"(?:ERROR|SUMMARY):\s*"
    r"(AddressSanitizer|UndefinedBehaviorSanitizer|MemorySanitizer|"
    r"ThreadSanitizer|LeakSanitizer):\s*([^\n]+)"
)
UBSAN_RE = re.compile(r"runtime error:\s*([^\n]+)")
TSAN_RE = re.compile(r"WARNING:\s*(ThreadSanitizer:[^\n]+)")
SIGNAL_RE = re.compile(r"(?:Program received signal|Received signal)\s+(SIG[A-Z0-9]+)")
ASCII_SIGNAL_RE = re.compile(r"\b(Segmentation fault|Aborted|Bus error|Illegal instruction)\b")
FRAME_RE = re.compile(r"^\s*#(\d+)\s+(?:0x[0-9a-fA-F]+\s+)?(?:in\s+)?(.+?)\s*$")
HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
PID_RE = re.compile(r"\b(?:pid|PID)\s*[:=]?\s*\d+\b")


@dataclass
class Finding:
    path: str
    sha256: str
    size: int
    kind: str
    sanitizer: str
    error: str
    signal: str
    frames: list[str]
    signature: str
    confidence: str


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_line(text: str) -> str:
    text = HEX_RE.sub("0x?", text)
    text = PID_RE.sub("pid=?", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_stack(text: str) -> list[str]:
    frames: list[tuple[int, str]] = []
    for line in text.splitlines():
        m = FRAME_RE.match(line)
        if not m:
            continue
        frame = normalize_line(m.group(2))
        if frame:
            frames.append((int(m.group(1)), frame))
    frames.sort(key=lambda item: item[0])
    return [frame for _, frame in frames[:8]]


def classify_text(text: str) -> tuple[str, str, str, str, list[str]]:
    sanitizer = ""
    error = ""
    signal = ""
    kind = "unclassified"

    m = SANITIZER_RE.search(text)
    if m:
        sanitizer = m.group(1)
        error = normalize_line(m.group(2))
        kind = "sanitizer"
    else:
        m = UBSAN_RE.search(text)
        if m:
            sanitizer = "UndefinedBehaviorSanitizer"
            error = normalize_line(m.group(1))
            kind = "sanitizer"
        else:
            m = TSAN_RE.search(text)
            if m:
                sanitizer = "ThreadSanitizer"
                error = normalize_line(m.group(1))
                kind = "sanitizer"

    m = SIGNAL_RE.search(text)
    if m:
        signal = m.group(1)
        kind = "signal" if kind == "unclassified" else kind
    else:
        m = ASCII_SIGNAL_RE.search(text)
        if m:
            signal = m.group(1)
            kind = "signal" if kind == "unclassified" else kind

    if kind == "unclassified" and "AddressSanitizer:DEADLYSIGNAL" in text:
        sanitizer = "AddressSanitizer"
        error = "DEADLYSIGNAL"
        kind = "sanitizer"

    frames = parse_stack(text)
    return kind, sanitizer, error, signal, frames


def analyze_bytes(label: str, data: bytes, max_bytes: int) -> Finding | None:
    digest = sha256_bytes(data)
    if len(data) > max_bytes:
        return Finding(
            path=label,
            sha256=digest,
            size=len(data),
            kind="skipped-large",
            sanitizer="",
            error=f"file exceeds max bytes ({max_bytes})",
            signal="",
            frames=[],
            signature="skipped-large",
            confidence="none",
        )

    if b"\x00" in data[:4096]:
        lowered = Path(label).name.lower()
        if not any(token in lowered for token in ("crash", "sig", "panic", "oom")):
            return None
        signature = f"opaque-crash-input:{digest[:16]}"
        return Finding(
            path=label,
            sha256=digest,
            size=len(data),
            kind="opaque-input",
            sanitizer="",
            error="no text crash report; input inventoried only",
            signal="",
            frames=[],
            signature=signature,
            confidence="low",
        )

    text = data.decode("utf-8", "replace")
    kind, sanitizer, error, signal, frames = classify_text(text)
    if kind == "unclassified":
        return None

    primary = frames[0] if frames else error or signal or kind
    signature = " | ".join(
        part for part in (kind, sanitizer, error, signal, primary) if part
    )
    return Finding(
        path=label,
        sha256=digest,
        size=len(data),
        kind=kind,
        sanitizer=sanitizer,
        error=error,
        signal=signal,
        frames=frames,
        signature=normalize_line(signature),
        confidence="high" if sanitizer or signal else "medium",
    )


def analyze_file(path: Path, max_bytes: int) -> Finding | None:
    return analyze_bytes(str(path), path.read_bytes(), max_bytes)


def iter_paths(inputs: list[str]) -> list[Path]:
    paths: list[Path] = []
    for raw in inputs:
        path = Path(raw)
        if path.is_dir():
            paths.extend(p for p in sorted(path.rglob("*")) if p.is_file())
        elif path.is_file():
            paths.append(path)
        else:
            raise FileNotFoundError(path)
    return paths


def render_markdown(findings: list[Finding], groups: dict[str, list[Finding]]) -> str:
    lines = [
        "# Crash triage",
        "",
        f"- 输入记录: {len(findings)}",
        f"- 去重组: {len(groups)}",
        "",
        "| 组 | 数量 | 类型 | 首个栈帧 | 成员 |",
        "|---|---:|---|---|---|",
    ]
    for idx, signature in enumerate(sorted(groups), start=1):
        members = groups[signature]
        first = members[0]
        frame = first.frames[0] if first.frames else first.error or first.signal
        names = ", ".join(f"`{Path(item.path).name}`" for item in members[:4])
        if len(members) > 4:
            names += f", +{len(members) - 4}"
        lines.append(
            f"| {idx} | {len(members)} | {first.kind}/{first.sanitizer or '-'} | "
            f"{frame or '-'} | {names} |"
        )
    lines.append("")
    lines.append("本结果只做日志归一化和去重，不证明可利用性；根因仍需按 FUZZING.md 验证。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Normalize and group sanitizer/signal crash logs."
    )
    parser.add_argument("paths", nargs="+", help="log files or directories")
    parser.add_argument("--json", dest="json_path", help="write structured findings")
    parser.add_argument("--markdown", dest="markdown_path", help="write grouped report")
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=8 * 1024 * 1024,
        help="inventory but do not parse files larger than this",
    )
    args = parser.parse_args(argv)

    stdin_requested = "-" in args.paths
    file_inputs = [item for item in args.paths if item != "-"]
    try:
        paths = iter_paths(file_inputs) if file_inputs else []
    except FileNotFoundError as exc:
        parser.error(f"input not found: {exc}")

    findings: list[Finding] = []
    input_count = len(paths)
    if stdin_requested:
        stdin_data = sys.stdin.buffer.read()
        finding = analyze_bytes("<stdin>", stdin_data, args.max_bytes)
        if finding is not None:
            findings.append(finding)
        input_count += 1
    for path in paths:
        try:
            finding = analyze_file(path, args.max_bytes)
        except OSError as exc:
            print(f"warning: cannot read {path}: {exc}", file=sys.stderr)
            continue
        if finding is not None:
            findings.append(finding)

    groups: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        groups[finding.signature].append(finding)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_files": input_count,
        "findings": [asdict(item) for item in findings],
        "groups": [
            {
                "signature": signature,
                "count": len(members),
                "members": [asdict(item) for item in members],
            }
            for signature, members in sorted(groups.items())
        ],
        "counts": Counter(item.kind for item in findings),
    }

    markdown = render_markdown(findings, groups)
    if args.json_path:
        json_out = Path(args.json_path)
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=dict) + "\n",
            encoding="utf-8",
        )
    if args.markdown_path:
        markdown_out = Path(args.markdown_path)
        markdown_out.parent.mkdir(parents=True, exist_ok=True)
        markdown_out.write_text(markdown, encoding="utf-8")
    if not args.json_path and not args.markdown_path:
        sys.stdout.write(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
