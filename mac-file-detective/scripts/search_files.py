#!/usr/bin/env python3
"""Find local macOS files from vague clues without modifying them."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", ".ssh", ".gnupg", ".Trash", "Library", "Mail",
    "Keychains", "Caches", "node_modules", "vendor", ".venv", "venv", "__pycache__",
    "dist", "build", "target", ".next", ".nuxt", ".cache", "DerivedData",
}
SENSITIVE_NAMES = {
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "known_hosts",
    "login.keychain-db", "cookies.sqlite", "cookies.binarycookies", "keychain-2.db",
}
SENSITIVE_ROOT_COMPONENTS = {"Library", "Mail", "Keychains", ".ssh", ".gnupg", ".Trash"}
PACKAGE_SUFFIXES = {".app", ".photoslibrary", ".bundle", ".framework", ".xcodeproj"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rtf", ".csv", ".tsv", ".json", ".jsonl", ".xml",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".log", ".html", ".htm",
    ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".py", ".rb",
    ".go", ".rs", ".java", ".kt", ".swift", ".c", ".h", ".cpp", ".hpp", ".sh",
    ".zsh", ".fish", ".sql",
}
OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx"}
KIND_EXTENSIONS = {
    "image": {".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp", ".tif", ".tiff", ".bmp", ".svg"},
    "document": {".pdf", ".txt", ".md", ".markdown", ".rtf", ".doc", ".docx", ".pages"},
    "spreadsheet": {".csv", ".tsv", ".xls", ".xlsx", ".numbers"},
    "presentation": {".ppt", ".pptx", ".key"},
    "code": TEXT_EXTENSIONS - {".txt", ".md", ".markdown", ".rtf", ".csv", ".tsv", ".log"},
    "archive": {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"},
    "audio": {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg"},
    "video": {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"},
}
STOPWORDS = {
    "the", "and", "with", "from", "that", "this", "file", "thing", "some", "about",
    "find", "saved", "created", "probably", "maybe", "last", "around", "show", "looking",
    "il", "lo", "la", "gli", "le", "un", "uno", "una", "con", "che", "questo", "questa",
    "file", "cosa", "circa", "forse", "probabilmente", "trova", "salvato", "creato", "scorso",
    "scorsa", "mese", "anno", "dove", "mio", "mia", "dei", "delle", "del", "della",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def query_terms(query: str) -> list[str]:
    terms: list[str] = []
    for token in re.findall(r"[^\W_]+", normalize(query), flags=re.UNICODE):
        if len(token) >= 3 and token not in STOPWORDS and not token.isdigit() and token not in terms:
            terms.append(token)
    return terms


def parse_date(value: str | None, end: bool = False) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def iso_timestamp(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def classify_kind(path: Path) -> str:
    extension = path.suffix.lower()
    for kind, extensions in KIND_EXTENSIONS.items():
        if extension in extensions:
            return kind
    return "other"


def excluded_path(path: Path, root: Path, include_hidden: bool) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return True
    for part in parts[:-1]:
        if part in EXCLUDED_DIRS or Path(part).suffix.lower() in PACKAGE_SUFFIXES:
            return True
        if not include_hidden and part.startswith("."):
            return True
    name = path.name.casefold()
    if name in SENSITIVE_NAMES or name.startswith(".env."):
        return True
    if not include_hidden and path.name.startswith("."):
        return True
    return path.is_symlink()


def fallback_files(roots: list[Path], include_hidden: bool, limit: int) -> tuple[list[Path], int]:
    files: list[Path] = []
    excluded = 0
    for root in roots:
        for current, dirs, names in os.walk(root, followlinks=False):
            current_path = Path(current)
            kept_dirs: list[str] = []
            for directory in dirs:
                child = current_path / directory
                if directory in EXCLUDED_DIRS or Path(directory).suffix.lower() in PACKAGE_SUFFIXES or (not include_hidden and directory.startswith(".")) or child.is_symlink():
                    excluded += 1
                else:
                    kept_dirs.append(directory)
            dirs[:] = kept_dirs
            for name in names:
                path = current_path / name
                if excluded_path(path, root, include_hidden):
                    excluded += 1
                    continue
                files.append(path)
                if len(files) >= limit:
                    return files, excluded
    return files, excluded


def spotlight_files(query: str, roots: list[Path], limit: int) -> tuple[list[Path], list[str]]:
    mdfind = shutil.which("mdfind")
    if not mdfind:
        return [], ["Spotlight command mdfind is unavailable; filesystem fallback was used."]
    found: list[Path] = []
    limitations: list[str] = []
    for root in roots:
        try:
            completed = subprocess.run(
                [mdfind, "-interpret", "-onlyin", str(root), query],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            limitations.append(f"Spotlight search did not complete for {root}.")
            continue
        if completed.returncode != 0:
            limitations.append(f"Spotlight could not search {root}; filesystem fallback was used.")
            continue
        for line in completed.stdout.splitlines():
            path = Path(line)
            if path.is_file() and path not in found:
                found.append(path)
                if len(found) >= limit:
                    return found, limitations
    return found, limitations


def zip_text(path: Path, limit: int = 800_000) -> str:
    chunks: list[str] = []
    consumed = 0
    try:
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if not name.endswith(".xml") or not name.startswith(("word/", "xl/", "ppt/")):
                    continue
                data = archive.read(name)
                consumed += len(data)
                if consumed > limit:
                    break
                text = re.sub(r"<[^>]+>", " ", data.decode("utf-8", errors="ignore"))
                chunks.append(re.sub(r"\s+", " ", text))
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return ""
    return " ".join(chunks)


def direct_text(path: Path, max_bytes: int = 800_000) -> str:
    try:
        if path.stat().st_size > max_bytes:
            return ""
        if path.suffix.lower() in TEXT_EXTENSIONS:
            return path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix.lower() in OFFICE_EXTENSIONS:
            return zip_text(path, max_bytes)
    except OSError:
        return ""
    return ""


def metadata(path: Path) -> dict[str, str]:
    mdls = shutil.which("mdls")
    if not mdls:
        return {}
    keys = ["kMDItemTextContent", "kMDItemKind", "kMDItemCreator", "kMDItemAuthors", "kMDItemWhereFroms"]
    result: dict[str, str] = {}
    for key in keys:
        try:
            completed = subprocess.run(
                [mdls, "-raw", "-name", key, str(path)],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        value = completed.stdout.strip()
        if completed.returncode == 0 and value not in {"", "(null)", "null"}:
            result[key] = value[:200_000]
    return result


def sanitize_snippet(value: str) -> str:
    value = re.sub(r"\b[A-Za-z0-9._%+-]([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b", r"\1***@\2", value)
    value = re.sub(r"(?i)\b(?:api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+", "[REDACTED SECRET]", value)
    value = re.sub(r"\b(?:sk|pk|ghp|xox[baprs])[-_][A-Za-z0-9_-]{16,}\b", "[REDACTED TOKEN]", value)
    return re.sub(r"\s+", " ", value).strip()[:360]


def make_snippet(text: str, terms: list[str], phrases: list[str]) -> str:
    if not text:
        return ""
    normalized = normalize(text)
    positions = [normalized.find(normalize(value)) for value in phrases + terms if normalize(value) in normalized]
    start = max(0, min(positions) - 100) if positions else 0
    return sanitize_snippet(text[start:start + 520])


def analyze_file(path: Path, terms: list[str], phrases: list[str], apps: list[str],
                 kind_filter: str, after: datetime | None, before: datetime | None,
                 spotlight_hit: bool, read_metadata: bool, read_content: bool) -> dict[str, Any] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
    created_ts = getattr(stat, "st_birthtime", None)
    created = datetime.fromtimestamp(created_ts, tz=timezone.utc) if created_ts is not None else None
    known_dates = [value for value in (created, modified) if value is not None]
    if after and before and not any(after <= value < before for value in known_dates):
        return None
    if after and not before and not any(value >= after for value in known_dates):
        return None
    if before and not after and not any(value < before for value in known_dates):
        return None
    kind = classify_kind(path)
    if kind_filter != "any" and kind != kind_filter:
        return None

    name_text = normalize(path.name)
    path_text = normalize(str(path.parent))
    content = direct_text(path) if read_content else ""
    info = metadata(path) if read_metadata or spotlight_hit else {}
    metadata_text = normalize(" ".join(info.values()))
    content_text = normalize(content + " " + info.get("kMDItemTextContent", ""))
    matched_terms: list[str] = []
    matched_phrases: list[str] = []
    fields: set[str] = set()
    reasons: list[str] = []
    score = 6.0 if spotlight_hit else 0.0

    for term in terms:
        normalized_term = normalize(term)
        matched = False
        if normalized_term in name_text:
            score += 9
            fields.add("filename")
            matched = True
        if normalized_term in path_text:
            score += 4
            fields.add("path")
            matched = True
        if normalized_term in content_text:
            score += 5
            fields.add("content")
            matched = True
        elif normalized_term in metadata_text:
            score += 2
            fields.add("metadata")
            matched = True
        if matched:
            matched_terms.append(term)

    for phrase in phrases:
        normalized_phrase = normalize(phrase)
        if normalized_phrase in name_text:
            score += 16
            fields.add("filename")
            matched_phrases.append(phrase)
        elif normalized_phrase in content_text:
            score += 12
            fields.add("content")
            matched_phrases.append(phrase)
        elif normalized_phrase in path_text or normalized_phrase in metadata_text:
            score += 8
            fields.add("metadata")
            matched_phrases.append(phrase)

    creator = " ".join(value for key, value in info.items() if key in {"kMDItemCreator", "kMDItemAuthors"})
    normalized_creator = normalize(creator)
    app_matches = [app for app in apps if normalize(app) in normalized_creator or normalize(app) in metadata_text]
    if apps and not app_matches:
        score -= 2
    if app_matches:
        score += 7 * len(app_matches)
        fields.add("creator")
        reasons.append(f"Creator metadata matches: {', '.join(app_matches)}.")

    total_clues = max(1, len(terms) + len(phrases))
    coverage = (len(set(matched_terms)) + len(set(matched_phrases))) / total_clues
    score += coverage * 10
    if spotlight_hit:
        reasons.append("Spotlight returned this file for the natural-language query.")
    if matched_terms:
        reasons.append(f"Matched terms: {', '.join(matched_terms)}.")
    if matched_phrases:
        reasons.append(f"Matched phrases: {', '.join(matched_phrases)}.")
    if after or before:
        reasons.append("File date is inside the requested range.")
        score += 3
        fields.add("date")
    if kind_filter != "any":
        reasons.append(f"File kind matches {kind_filter}.")
        score += 3
        fields.add("kind")

    has_structured_only = bool((after or before or kind_filter != "any" or apps) and not terms and not phrases)
    if score <= 0 or (not matched_terms and not matched_phrases and not spotlight_hit and not has_structured_only):
        return None

    if score >= 35 and coverage >= 0.66 and len(fields) >= 2:
        label = "STRONG MATCH"
    elif score >= 20 and coverage >= 0.4:
        label = "LIKELY MATCH"
    else:
        label = "POSSIBLE MATCH"

    return {
        "path": str(path.resolve()),
        "name": path.name,
        "extension": path.suffix.lower(),
        "kind": kind,
        "size_bytes": stat.st_size,
        "created_at": iso_timestamp(created_ts),
        "modified_at": iso_timestamp(stat.st_mtime),
        "creator": sanitize_snippet(creator),
        "score": round(score, 2),
        "coverage": round(coverage, 3),
        "label": label,
        "matched_terms": matched_terms,
        "matched_phrases": matched_phrases,
        "matched_fields": sorted(fields),
        "reasons": reasons,
        "snippet": make_snippet(content + " " + info.get("kMDItemTextContent", ""), terms, phrases),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="Natural-language memory of the file")
    parser.add_argument("output", type=Path, help="Search evidence JSON")
    parser.add_argument("--root", action="append", type=Path, required=True, help="Absolute search root; repeat as needed")
    parser.add_argument("--term", action="append", default=[], help="Important search term; repeat as needed")
    parser.add_argument("--phrase", action="append", default=[], help="Remembered exact phrase; repeat as needed")
    parser.add_argument("--kind", choices=["any", *KIND_EXTENSIONS], default="any")
    parser.add_argument("--app", action="append", default=[], help="Likely creator application")
    parser.add_argument("--after", help="Inclusive ISO date or datetime")
    parser.add_argument("--before", help="Exclusive ISO date or datetime")
    parser.add_argument("--spotlight", choices=["auto", "on", "off"], default="auto")
    parser.add_argument("--max-scan-files", type=int, default=25_000)
    parser.add_argument("--max-content-files", type=int, default=5_000, help="Maximum non-Spotlight files whose contents may be read")
    parser.add_argument("--max-results", type=int, default=25)
    parser.add_argument("--include-hidden", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.max_scan_files < 1 or args.max_content_files < 0 or args.max_results < 1:
        raise SystemExit("Search limits must be positive.")
    roots: list[Path] = []
    for root in args.root:
        resolved = root.expanduser().resolve()
        if not resolved.is_dir():
            raise SystemExit(f"Search root is not a directory: {resolved}")
        if resolved == Path("/"):
            raise SystemExit("Refusing to search the entire disk. Choose one or more specific folders.")
        if any(part in SENSITIVE_ROOT_COMPONENTS for part in resolved.parts):
            raise SystemExit(f"Refusing to search a sensitive system or credential location: {resolved}")
        roots.append(resolved)

    terms = []
    for term in args.term or query_terms(args.query):
        if normalize(term) not in {normalize(item) for item in terms}:
            terms.append(term)
    phrases = list(dict.fromkeys(args.phrase))
    after = parse_date(args.after)
    before = parse_date(args.before, end=True)
    if after and before and after >= before:
        raise SystemExit("--after must be earlier than --before.")

    spotlight: list[Path] = []
    limitations: list[str] = []
    if args.spotlight != "off":
        spotlight, spotlight_limits = spotlight_files(args.query, roots, args.max_scan_files)
        limitations.extend(spotlight_limits)
        if args.spotlight == "on" and not shutil.which("mdfind"):
            raise SystemExit("Spotlight was required but mdfind is unavailable.")

    fallback, excluded = fallback_files(roots, args.include_hidden, args.max_scan_files)
    all_paths: list[Path] = []
    for path in [*spotlight, *fallback]:
        matching_root = next((root for root in roots if path == root or root in path.parents), None)
        if not matching_root or excluded_path(path, matching_root, args.include_hidden):
            continue
        if path not in all_paths:
            all_paths.append(path)
        if len(all_paths) >= args.max_scan_files:
            break

    spotlight_set = {path.resolve() for path in spotlight}
    candidates: list[dict[str, Any]] = []
    content_reads = 0
    content_candidates_skipped = 0
    for path in all_paths:
        normalized_name_path = normalize(path.name + " " + str(path.parent))
        path_clue_match = any(normalize(value) in normalized_name_path for value in [*terms, *phrases])
        content_capable = path.suffix.lower() in TEXT_EXTENSIONS | OFFICE_EXTENSIONS
        spotlight_hit = path.resolve() in spotlight_set
        read_content = content_capable and (spotlight_hit or path_clue_match)
        if not read_content and content_capable:
            if content_reads < args.max_content_files:
                read_content = True
            else:
                content_candidates_skipped += 1
        if read_content and not spotlight_hit:
            content_reads += 1
        item = analyze_file(
            path, terms, phrases, args.app, args.kind, after, before,
            spotlight_hit, spotlight_hit or bool(args.app), read_content,
        )
        if item:
            candidates.append(item)
    candidates.sort(key=lambda item: (-item["score"], -item["coverage"], item["modified_at"] or "", item["path"]))
    candidates = candidates[:args.max_results]
    for index, item in enumerate(candidates, start=1):
        item["id"] = f"MFD-{index:03d}"

    if len(fallback) >= args.max_scan_files:
        limitations.append(f"Filesystem scan reached the {args.max_scan_files:,}-file limit; additional files were not inspected.")
    if content_candidates_skipped:
        limitations.append(f"Content extraction reached the {args.max_content_files:,}-file limit; {content_candidates_skipped:,} additional text-like files were evaluated by name, path, and available metadata only.")
    limitations.extend([
        "Spotlight coverage depends on the local index and privacy settings.",
        "Visual details such as colors, logos, people, and layout require preview inspection.",
        "Creation dates may be absent or changed when files are copied; modification dates are supporting evidence only.",
        "Sensitive and system locations were excluded by default, and no file was opened or modified.",
    ])

    result = {
        "schema_version": "1.0",
        "generated_at": utc_now(),
        "query": args.query,
        "roots": [str(root) for root in roots],
        "filters": {
            "terms": terms,
            "phrases": phrases,
            "kind": args.kind,
            "applications": args.app,
            "after": args.after,
            "before": args.before,
            "include_hidden": args.include_hidden,
        },
        "stats": {
            "spotlight_candidates": len(spotlight),
            "filesystem_candidates": len(fallback),
            "unique_files_inspected": len(all_paths),
            "non_spotlight_content_files_read": content_reads,
            "content_files_skipped_at_limit": content_candidates_skipped,
            "excluded_entries": excluded,
            "returned_candidates": len(candidates),
            "scan_limit": args.max_scan_files,
        },
        "candidates": candidates,
        "limitations": list(dict.fromkeys(limitations)),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Inspected {len(all_paths):,} local files across {len(roots)} root(s).")
    print(f"Returned {len(candidates)} ranked candidate(s).")
    print(f"Evidence: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
