"""Export allow-listed project files to a public checkout and scan them for private data.

Usage:  python scripts/export_public.py --dest <path-to-public-checkout> [--check-only]

Only the paths in ALLOW are copied (directories are mirrored: stale files inside them are removed).
The destination's .git directory is never touched. After copying, every exported text file is scanned
for personal filesystem paths, email addresses (other than GitHub noreply), masked account markers and
key/token patterns. Any finding makes the script exit with status 1. Findings are reported by file and
category only; matched values are never printed.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOW = ["src", "tests", "docs", ".github", "scripts/export_public.py", "README.md", "LICENSE",
         "THIRD_PARTY_NOTICES.md", "CHANGELOG.md", "SECURITY.md", "CONTRIBUTING.md", "AGENTS.md", "CLAUDE.md",
         ".claude/skills",
         "pyproject.toml", "requirements.lock.txt", ".gitignore", ".gitattributes"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", "build", "dist"}
SKIP_SUFFIX = {".pyc", ".pyo", ".egg-info"}
TEXT_SUFFIX = {".py", ".md", ".yaml", ".yml", ".toml", ".txt", ".cfg", ".ini", ".json", ""}

CHECKS = {
    "windows_user_path": re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+", re.I),
    "posix_home_path": re.compile(r"(?<![\w.])/(home|Users)/[A-Za-z0-9_.-]+/", re.I),
    "email_address": re.compile(r"[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com)[A-Za-z0-9.-]+\.(com|net|org|io|my)\b", re.I),
    "masked_account": re.compile(r"\*{3,}\d{3}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "github_token": re.compile(r"\b(ghp_|gho_|ghs_|github_pat_)[A-Za-z0-9_]{20,}"),
    "aws_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "slack_token": re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}"),
    "env_assignment_secret": re.compile(r"(?i)\b(password|passwd|secret|api_key|token)\s*=\s*['\"][^'\"]{6,}['\"]"),
}


def _skip(p: Path) -> bool:
    return any(part in SKIP_PARTS or part.endswith(".egg-info") for part in p.parts) or p.suffix in SKIP_SUFFIX


def export(dest: Path) -> list[Path]:
    copied = []
    for rel in ALLOW:
        src = ROOT / rel
        if not src.exists():
            continue
        target = dest / rel
        if src.is_dir():
            if target.exists():
                shutil.rmtree(target)
            for f in src.rglob("*"):
                if f.is_file() and not _skip(f.relative_to(ROOT)):
                    t = dest / f.relative_to(ROOT)
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, t)
                    copied.append(t)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            copied.append(target)
    return copied


def scan(base: Path) -> list[tuple[str, str]]:
    findings = []
    for f in base.rglob("*"):
        if not f.is_file() or ".git" in f.relative_to(base).parts or _skip(f.relative_to(base)):
            continue
        if f.suffix.lower() not in TEXT_SUFFIX:
            findings.append((str(f.relative_to(base)), "non_text_file_review_manually"))
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        for name, rx in CHECKS.items():
            if rx.search(text):
                findings.append((str(f.relative_to(base)), name))
    return findings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dest", required=True)
    ap.add_argument("--check-only", action="store_true", help="only scan the destination")
    a = ap.parse_args(argv)
    dest = Path(a.dest).resolve()
    if dest == ROOT:
        print("refusing to export onto the source tree", file=sys.stderr)
        return 2
    if not a.check_only:
        dest.mkdir(parents=True, exist_ok=True)
        n = len(export(dest))
        print(f"exported {n} files")
    findings = scan(dest)
    for path, kind in findings:
        print(f"FINDING {kind}: {path}")
    print("scan clean" if not findings else f"{len(findings)} finding(s): review before publishing")
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
