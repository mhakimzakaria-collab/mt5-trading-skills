# MASI Phase 4.1: local live validation runbook (Windows PowerShell)

_Updated for the corrective checkpoint (H-1, H-2, M-1 to M-3, L-1 to L-3)._

**Status: instructions only. Live validation has NOT been run and has NOT passed.** It passes only when the maintainer has run these steps on real MT5 data and the results have been reviewed.

What it is for: a read-only comparison of profiles A1, B and C, in both Market Intelligence and Account-Aware modes, across all 14 instruments, using **one** saved market snapshot. Every run analyses identical inputs.

Hard rules (unchanged):
- MASI never places, modifies or cancels orders. The adapter is a read-only allow-list (`masi safety` prints it).
- Do not change your existing private development repository. Everything below runs in a separate clone with its own virtual environment.
- Do not share `runs/`, `state/`, `config/*.yaml`, `snapshot.json` or raw `scalp_*.json` files. A snapshot contains the broker server, the company name, the masked login, the balance, the equity and the free margin. Share only the sanitized `report.md`.

Branch under test: `feature/phase-4.1-opportunity-calibration` at the head commit named in PR #1 after the corrective checkpoint. Record the exact hash in step 1.

What changed since the first version of this runbook:
- Setups follow their zones through group changes, and a consumed or expired setup cannot come back (H-1). Step 7 checks this on live data with `--previous`.
- With B and C, one touch cycle yields one executable setup. A cross-type duplicate is marked `dup of` and fails `DUPLICATE_OPPORTUNITY` (M-2). Same-zone duplicate ENTRY_READY plans are now expected to be **none for every profile**.
- The live provider's 500-candle windows can start after a zone was formed. The scan then discloses `setup_walk_note` (history truncated, evidence warm-up), and the report lists it.
- A stale local `*.example.yaml` now stops with a clear migration message, and a deprecated `plan.max_chase_atr` override prints a warning (L-1, L-2).
- The comparison script is part of the repository: `scripts/live_compare.py`.
- The holdout registry (research only) is never touched by these live commands.

---

## 0. Before you start
- Use a weekday during liquid hours, so that quotes are fresh. The London/New York overlap is ideal.
- The MT5 terminal is running, connected and logged in. MASI attaches to it and never passes credentials.
- Python 3.12 or 3.13 and Git are installed.
- If you have set `MASI_HOME` or `MASI_CONFIG_DIR` globally, step 2 overrides them for this session only. This matters: otherwise the clone could read your private repo's config and state.

## 1. Separate clone of the feature branch
```powershell
$Root = Join-Path $env:USERPROFILE "masi-validation"
New-Item -ItemType Directory -Force $Root | Out-Null
Set-Location $Root
git clone --branch feature/phase-4.1-opportunity-calibration https://github.com/mhakimzakaria-collab/mt5-trading-skills.git masi-4.1
Set-Location (Join-Path $Root "masi-4.1")
git log -1 --format="%H %s"            # record this hash; it must match the head commit named in PR #1
git status --short                      # expect no output
```

## 2. Isolated environment
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # this PowerShell window only
py -3.13 -m venv .venv                  # or: py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[live]"

# Pin MASI to THIS clone for this session (config, runs/ and state/ stay inside the clone):
$env:MASI_HOME       = (Get-Location).Path
$env:MASI_CONFIG_DIR = Join-Path (Get-Location).Path "config"
New-Item -ItemType Directory -Force $env:MASI_CONFIG_DIR | Out-Null
```

**Config.** The packaged defaults are complete: `read_balance: true`, 15 % cost-to-stop, and the risk defaults. If your broker needs symbol overrides, copy **only** your user override files (`engine.yaml`, and `risk.yaml` if you have one) from your private repo into `.\config\`. They are gitignored.
- **Do not copy any `*.example.yaml`.** A local `config\engine.example.yaml` takes precedence over the packaged defaults. One left over from v0.4.0 is now refused with "out-of-date copy of the packaged defaults" and the steps to migrate. MASI never rewrites your files.
- If a command prints `config warning: ... plan.max_chase_atr is deprecated`, move that value to `setup.pullback_limit_max_atr` in `config\engine.yaml`. It does not stop the run.
- **Do not copy `state\`.** Snapshot-based runs never write account state.

## 3. Offline sanity checks
```powershell
python -m unittest discover -s tests -t .   # expect: Ran 373 tests ... OK (skipped=1 on Windows)
masi safety                                  # order_send, order_check, positions_get must be under "explicitly_denied"
masi --help | Select-Object -First 3         # expect "never trades"
```
Stop here if the tests fail.

## 4. One live snapshot: all 14 instruments, read-only
```powershell
masi clock                                   # broker clock verification
masi symbols                                 # all 14 canonical instruments should resolve to a broker symbol
masi market                                  # writes runs\<run_id>\snapshot.json and runs\LATEST
$RunId = (Get-Content .\runs\LATEST).Trim()
masi verify-snapshot $RunId                  # hash must verify
$RunId
```
If any of the 14 instruments (XAUUSD, XAGUSD, EURUSD, GBPUSD, USDJPY, AUDUSD, USDCHF, USDCAD, NAS100, US30, SPX500, GER40, WTI, BRENT) does not resolve, note it. Add a `broker_symbol_overrides` entry to `config\engine.yaml`, then repeat step 4.

## 5. Same snapshot: three profiles × two modes
```powershell
$Out = Join-Path $Root "out-$RunId"
New-Item -ItemType Directory -Force $Out | Out-Null
foreach ($p in "A1","B","C") {
  foreach ($m in "intelligence","account") {
    masi scalp --provider snapshot --source $RunId --profile $p --mode $m --json 2> "$Out\err_${p}_${m}.txt" |
      Out-File -Encoding utf8 "$Out\scalp_${p}_${m}.json"
    "{0}/{1}: exit {2}" -f $p, $m, $LASTEXITCODE
  }
}
```
- Profile C walks the last 500 closed M1 candles. Expect about the same time per symbol as A1. Without M1 data it falls back to M5 and says so.
- Every exit code should be 0. An `err_*.txt` file may contain local paths, so do not share it unedited.

For a human-readable view of every technical opportunity, with its rejection reasons, setup lifecycle and entry type:
```powershell
masi scalp --provider snapshot --source $RunId --profile A1 --mode intelligence
masi scalp --provider snapshot --source $RunId --profile C  --mode intelligence
```

## 6. Sanitized comparison report
The script is in the clone (`scripts\live_compare.py`). It only reads JSON and never imports MetaTrader5.
```powershell
python scripts\live_compare.py $Out "$Out\report.md"
```
How the report is built and sanitized:
- **What it copies:** a whitelist of technical fields only, per symbol and per profile/mode:
  - setup ID (truncated), entry type and `dup of` (the setup a cross-type duplicate defers to);
  - setup state, lifecycle and opportunity class;
  - order type, direction and touches;
  - technical, execution and account rejections, account warnings and limitations;
  - failed checks, cost share of SL, net R:R to T1, and the primary reason.
- **What it never reads:** balances, money amounts, lots, server, company or login.
- **The safety net:** before writing, it scans for e-mail addresses, Windows or home paths and long digit runs. If any appear, it writes nothing.

The report also prints three consistency sections:
- **Snapshot hash:** must be a single value, which shows that all six runs used the same snapshot.
- **Mode consistency:** technical setups must be identical between modes, because only the account layer may differ.
- **Same-zone duplicates:** multiple ENTRY_READY plans on one zone group that are not marked `dup of`. Expected: **none, for every profile** (finding M-2 is corrected). The report also counts the plans marked as duplicates.
- **Setup-walk disclosures:** symbols whose setup walk started after some zones were formed (truncated history). These are expected with live windows; they mean earlier touches were not visible and new setups waited for the evidence warm-up.

## 7. Consecutive-scan continuity (recommended; checks the H-1 correction on live data)
After 10 to 15 minutes, repeat steps 4 and 5 into a new folder, then build the report against the first scan:
```powershell
$Prev = $Out
# ... steps 4 and 5 again, which set a new $RunId and $Out ...
python scripts\live_compare.py $Out "$Out\report.md" --previous $Prev
```
The "Consecutive-scan continuity" section of the report must show:
- **Resurrections: none.** A setup that was CONSUMED, EXPIRED or INVALIDATED must not reappear in a live state.
- Live setups keep their ID (the count of setups that kept their ID).
- "New setups on zones of a consumed setup" is a review list, not automatically wrong. Such a setup is legitimate only if price moved away by at least `rearm_atr` between the scans. Check it on the chart.

Record any violation with the symbol and the two snapshot hashes. Repeat a few times during the session if you can.

## 8. Optional: Profile A baseline (v0.4.0-alpha) on the same snapshot
```powershell
git fetch origin tag v0.4.0-alpha
python scripts\baseline_compare.py --snapshot ".\runs\$RunId\snapshot.json" --json "$Out\baseline_compare.json"
```
Keep `baseline_compare.json` local: it holds prices and is not sanitized.

## 9. What to send back for review
- `report.md` from step 6, and the one from step 7 if you ran it.
- The commit hash from step 1, the Python version, and the exit codes from step 5.
- Nothing else. Specifically: not `snapshot.json`, `runs\`, `state\`, `config\*.yaml`, raw `scalp_*.json` or `err_*.txt`.

## 10. Clean-up
```powershell
deactivate
Remove-Item Env:\MASI_HOME, Env:\MASI_CONFIG_DIR
```
You can delete the whole `$Root` folder afterwards. Your private development repository was never touched.

## Recording results (do not pre-fill)
| item | result |
|---|---|
| 373 tests on Windows | _pending_ |
| 14/14 instruments resolved | _pending_ |
| 6/6 runs exit 0, single snapshot hash | _pending_ |
| technical setups identical between modes (A1/B/C) | _pending_ |
| no same-zone duplicate ENTRY_READY (A1, B, C) | _pending_ |
| consecutive scans: no consumed/expired setup resurrected (`--previous` report) | _pending_ |
| setup-walk disclosures reviewed | _pending_ |
| no order, modify or cancel call attempted (`masi safety`, adapter log) | _pending_ |
