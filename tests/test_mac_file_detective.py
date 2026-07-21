from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "mac-file-detective"
SCRIPTS = SKILL / "scripts"
FIXTURE = ROOT / "tests" / "fixtures" / "search-root"


class MacFileDetectiveTests(unittest.TestCase):
    def run_script(self, script: str, *args: object, expected: int = 0) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["python3", str(SCRIPTS / script), *map(str, args)],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.assertEqual(result.returncode, expected, result.stdout)
        return result

    def search(self, root: Path, output: Path, query: str, *extra: object) -> dict:
        self.run_script(
            "search_files.py", query, output,
            "--root", root, "--spotlight", "off", *extra,
        )
        return json.loads(output.read_text(encoding="utf-8"))

    def test_finds_content_without_exact_filename(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "search.json"
            data = self.search(
                FIXTURE, output, "the green pricing table I saved",
                "--phrase", "green pricing table",
            )
            self.assertGreater(len(data["candidates"]), 0)
            best = data["candidates"][0]
            self.assertEqual(best["name"], "pricing-notes-042.txt")
            self.assertIn(best["label"], {"STRONG MATCH", "LIKELY MATCH"})
            self.assertIn("content", best["matched_fields"])
            self.assertNotIn("secret-pricing.txt", {item["name"] for item in data["candidates"]})
            self.assertGreater(data["stats"]["excluded_entries"], 0)

    def test_kind_and_date_filters_reduce_results(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copied = Path(temp) / "root"
            shutil.copytree(FIXTURE, copied)
            invoice = copied / "Invoices" / "design-studio-march.txt"
            march = datetime(2026, 3, 15, tzinfo=timezone.utc).timestamp()
            os.utime(invoice, (march, march))
            output = Path(temp) / "search.json"
            data = self.search(
                copied, output, "Northstar invoice",
                "--kind", "document", "--after", "2026-03-01", "--before", "2026-04-01",
            )
            self.assertEqual([item["name"] for item in data["candidates"]], ["design-studio-march.txt"])
            self.assertIn("date", data["candidates"][0]["matched_fields"])

    def test_report_applies_manual_visual_review(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            search_path = temp_path / "search.json"
            report_path = temp_path / "FILE-DETECTIVE-REPORT.md"
            data = self.search(FIXTURE, search_path, "pricing or onboarding", "--term", "pricing", "--term", "onboarding")
            pricing = next(item for item in data["candidates"] if item["name"] == "pricing-notes-042.txt")
            onboarding = next(item for item in data["candidates"] if item["name"] == "onboarding-wireframe.txt")
            review_path = temp_path / "review.json"
            review_path.write_text(json.dumps({
                "decisions": [
                    {"candidate_id": pricing["id"], "decision": "CONFIRMED", "reason": "Preview contains the remembered green pricing table."},
                    {"candidate_id": onboarding["id"], "decision": "REJECTED", "reason": "Preview is blue and contains an onboarding checklist."},
                ]
            }), encoding="utf-8")
            self.run_script("generate_report.py", search_path, report_path, "--review", review_path)
            report = report_path.read_text(encoding="utf-8")
            self.assertIn("**STRONG MATCH**", report)
            self.assertIn("Preview contains the remembered green pricing table.", report)
            self.assertIn("Rejected after inspection", report)
            self.assertIn(str((FIXTURE / "Projects" / "pricing-notes-042.txt").resolve()), report)

    def test_preview_script_skips_executable_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            executable = temp_path / "do-not-open.sh"
            executable.write_text("#!/bin/sh\necho unsafe\n", encoding="utf-8")
            search_path = temp_path / "search.json"
            search_path.write_text(json.dumps({
                "candidates": [{"id": "MFD-001", "path": str(executable)}]
            }), encoding="utf-8")
            manifest_path = temp_path / "previews.json"
            self.run_script("create_previews.py", search_path, temp_path / "previews", manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["previews"][0]["result"], "SKIPPED")

    def test_refuses_entire_disk_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            result = self.run_script(
                "search_files.py", "anything", Path(temp) / "search.json",
                "--root", "/", "--spotlight", "off", expected=1,
            )
            self.assertIn("Refusing to search the entire disk", result.stdout)

    def test_refuses_sensitive_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            sensitive = Path(temp) / "Library" / "Mail"
            sensitive.mkdir(parents=True)
            result = self.run_script(
                "search_files.py", "anything", Path(temp) / "search.json",
                "--root", sensitive, "--spotlight", "off", expected=1,
            )
            self.assertIn("Refusing to search a sensitive", result.stdout)


if __name__ == "__main__":
    unittest.main()
