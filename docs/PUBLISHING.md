# Publishing changes safely (private development → public repository)

This public repository has its **own, sanitized Git history**. Day-to-day development may happen in a separate private working repository that also holds local snapshots, account state and unsanitized notes. **Never push that private history here.**

## Procedure for each public update
1. **Develop and test privately.** The full suite must pass: `python -m unittest discover -s tests -t .`.
2. **Export only allow-listed files** into a clean checkout of this public repository:
   ```bash
   python scripts/export_public.py --dest <path-to-public-checkout>
   ```
   The script copies only the allow-listed paths (source, tests, docs, packaging, workflow, public documents), never `runs/`, `state/`, `config/*.yaml`, private notes, logs or virtual environments. It then scans the destination for personal paths, emails, account markers and key/token patterns, and exits non-zero on any finding.
3. **Review in the public checkout:**
   - `git status` and `git diff`: only intended changes;
   - `git config user.email`: must be the GitHub noreply address;
   - run the test suite and `masi demo` again.
4. **Commit and push.** Commit with a descriptive message, then push to `main`. Never force-push, never use `--all` or `--mirror`, and push only explicitly approved tags.
5. **Check CI.** Confirm the GitHub Actions run is green before tagging a release.

## Never publish
Real account identifiers, balances or equity; credentials or tokens; `.env` files; local config overrides; snapshots (`runs/`); account or clock state (`state/`); logs; raw broker datasets; live broker charts; private development history or baseline tags; personal names, emails or filesystem paths.
