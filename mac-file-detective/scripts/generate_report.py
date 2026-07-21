#!/usr/bin/env python3
"""Generate a native Markdown report from Mac File Detective evidence."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def format_bytes(value: int) -> str:
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    if value < 1024 * 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MB"
    return f"{value / (1024 * 1024 * 1024):.1f} GB"


def local_link(path: str, label: str) -> str:
    return f"[{label}](<{path}>)"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("search", type=Path)
    parser.add_argument("markdown", type=Path)
    parser.add_argument("--previews", type=Path)
    parser.add_argument("--review", type=Path)
    return parser.parse_args()


def validate_decisions(review: dict[str, Any], candidate_ids: set[str]) -> dict[str, dict[str, str]]:
    decisions: dict[str, dict[str, str]] = {}
    for item in review.get("decisions", []):
        candidate_id = item.get("candidate_id")
        decision = item.get("decision")
        reason = str(item.get("reason", "")).strip()
        if candidate_id not in candidate_ids:
            raise ValueError(f"Unknown candidate ID in review: {candidate_id}")
        if candidate_id in decisions:
            raise ValueError(f"Duplicate review decision: {candidate_id}")
        if decision not in {"CONFIRMED", "BOOST", "REJECTED"}:
            raise ValueError(f"Invalid review decision for {candidate_id}: {decision}")
        if not reason:
            raise ValueError(f"Review decision for {candidate_id} requires a reason.")
        decisions[candidate_id] = {"decision": decision, "reason": reason}
    return decisions


def main() -> int:
    args = parse_args()
    search = json.loads(args.search.read_text(encoding="utf-8"))
    preview_data = json.loads(args.previews.read_text(encoding="utf-8")) if args.previews else {"previews": []}
    review_data = json.loads(args.review.read_text(encoding="utf-8")) if args.review else {"decisions": []}
    preview_map = {
        item["candidate_id"]: item["preview_path"]
        for item in preview_data.get("previews", [])
        if item.get("result") == "CREATED" and item.get("preview_path")
    }
    candidate_ids = {item["id"] for item in search.get("candidates", [])}
    decisions = validate_decisions(review_data, candidate_ids)

    candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for item in search.get("candidates", []):
        enriched = dict(item)
        review = decisions.get(item["id"])
        enriched["review"] = review
        if review and review["decision"] == "CONFIRMED":
            enriched["final_label"] = "STRONG MATCH"
            enriched["review_rank"] = 2
        elif review and review["decision"] == "BOOST":
            enriched["final_label"] = "LIKELY MATCH" if item["label"] == "POSSIBLE MATCH" else item["label"]
            enriched["review_rank"] = 1
        elif review and review["decision"] == "REJECTED":
            enriched["final_label"] = "REJECTED"
            enriched["review_rank"] = -1
            rejected.append(enriched)
            continue
        else:
            enriched["final_label"] = item["label"]
            enriched["review_rank"] = 0
        candidates.append(enriched)
    candidates.sort(key=lambda item: (-item["review_rank"], -item["score"], item["path"]))

    best_label = candidates[0]["final_label"] if candidates else "NO MATCH"
    lines = [
        "# Mac File Detective",
        "",
        f"> **{best_label}** — Search completed locally. No files were modified or opened.",
        "",
        f"Query: **{escape(search['query'])}**  ",
        f"Generated: `{search['generated_at']}`",
        "",
        "## Search scope",
        "",
    ]
    for root in search.get("roots", []):
        lines.append(f"- `{root}`")
    filters = search.get("filters", {})
    lines.extend([
        "",
        f"Terms: `{', '.join(filters.get('terms', [])) or 'none'}`  ",
        f"Exact phrases: `{', '.join(filters.get('phrases', [])) or 'none'}`  ",
        f"Kind: `{filters.get('kind', 'any')}`  ",
        f"Date range: `{filters.get('after') or 'open'} → {filters.get('before') or 'open'}`",
        "",
        "## Ranked candidates",
        "",
    ])

    if not candidates:
        lines.extend([
            "No credible candidate was found in the searched scope. This does not prove the file is absent from the Mac.",
            "",
        ])
    else:
        lines.extend([
            "| # | Result | File | Kind | Modified | Score | Why |",
            "|---:|---|---|---|---|---:|---|",
        ])
        for index, item in enumerate(candidates[:10], start=1):
            why = item["review"]["reason"] if item.get("review") else " ".join(item.get("reasons", []))
            lines.append(
                f"| {index} | **{item['final_label']}** | {local_link(item['path'], escape(item['name']))} | "
                f"{item['kind']} | {item.get('modified_at') or 'unknown'} | {item['score']:.1f} | {escape(why)} |"
            )
        lines.append("")

    for item in candidates[:10]:
        lines.extend([
            f"### {item['id']} — {item['final_label']}",
            "",
            f"- File: {local_link(item['path'], escape(item['path']))}",
            f"- Type and size: `{item['kind']}` · {format_bytes(item['size_bytes'])}",
            f"- Created: `{item.get('created_at') or 'unknown'}`",
            f"- Modified: `{item.get('modified_at') or 'unknown'}`",
            f"- Matched fields: `{', '.join(item.get('matched_fields', [])) or 'Spotlight only'}`",
            f"- Match coverage: `{item.get('coverage', 0) * 100:.0f}%`",
        ])
        if item.get("review"):
            lines.append(f"- Manual review: **{item['review']['decision']}** — {item['review']['reason']}")
        for reason in item.get("reasons", []):
            lines.append(f"- Evidence: {reason}")
        if item.get("snippet"):
            lines.extend(["- Sanitized excerpt:", "", f"> {escape(item['snippet'])}", ""])
        preview = preview_map.get(item["id"])
        if preview:
            lines.extend([f"![Preview for {item['id']}](<{preview}>)", ""])
        else:
            lines.append("")

    if rejected:
        lines.extend(["## Rejected after inspection", ""])
        for item in rejected:
            lines.append(f"- `{item['id']}` {local_link(item['path'], escape(item['name']))}: {item['review']['reason']}")
        lines.append("")

    stats = search.get("stats", {})
    lines.extend([
        "## Search integrity",
        "",
        f"- Inspected {stats.get('unique_files_inspected', 0):,} unique local files.",
        f"- Spotlight supplied {stats.get('spotlight_candidates', 0):,} candidates; bounded filesystem search supplied {stats.get('filesystem_candidates', 0):,}.",
        f"- Excluded {stats.get('excluded_entries', 0):,} sensitive, hidden, system, dependency, package, or symlink entries.",
        "- No candidate was moved, renamed, deleted, edited, uploaded, or opened.",
        "",
        "## Limitations",
        "",
    ])
    for limitation in search.get("limitations", []):
        lines.append(f"- {limitation}")

    args.markdown.parent.mkdir(parents=True, exist_ok=True)
    args.markdown.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print(f"Result: {best_label}")
    print(f"Report: {args.markdown.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
