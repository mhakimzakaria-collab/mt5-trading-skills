# MASI Phase 4.1: local live validation runbook (Windows PowerShell)

_Updated for the final SND entry-integrity correction (validated code commit `9aa47cc`)._

**Status: instructions only. Live validation has NOT been run and has NOT passed.** It passes only when the maintainer has run these steps on real MT5 data and the results have been reviewed.

What it is for: a read-only comparison of profiles A1, B and C, in both Market Intelligence and Account-Aware modes, across all 14 instruments, using **one** saved market snapshot. Every run analyses identical inputs.

Hard rules (unchanged):
- MASI never places, modifies or cancels orders. The adapter is a read-only allow-list (`masi safety` prints it).
- Do not change your existing private development repository. Everything below runs in a separate clone with its own virtual environment.
- Do not share `runs/`, `state/`, `config/*.yaml`, `snapshot.json` or raw `scalp_*.json` files. A snapshot contains the broker server, the company name, the masked login, the balance, the equity and the free margin. Share only the sanitized `report.md`.

Branch under test: `feature/phase-4.1-opportunity-calibration`. **Validated code commit: `9aa47cc`** (SND entry
integrity correction plus the closed-candle check). Later commits on the branch may change documentation only;
step 1 verifies that `src`, `tests`, `scripts` and `pyproject.toml` are identical to `9aa47cc`. Record the exact
head hash in step 1.

What changed since the previous version of this runbook:
- **SND entry integrity (final correction).** A Type 2 setup keeps its original touched zone: identity, touch
  evidence, stop anchor and entry range. Group merges cannot move the entry onto an untouched zone, and an
  EXHAUSTED zone never anchors or defines a default A1 entry (`docs/snd-setup-lifecycle.md`). Expect **fewer**
  ENTRY_READY setups than at `2302819`; that is intended. Plans now show `touched_zone_id`.
- **Explicit validation blockers.** A failed test run, a snapshot that fails `verify-snapshot`, a non-zero exit
  code from any analysis run and a failed closed-candle check are recorded in `BLOCKERS.txt` and stop acceptance.
- **Closed-candle check.** A timestamp divisible by 300 is not proof that a candle closed. Step 8 runs
  `scripts/check_snapshot_candles.py`, which checks every candle's close against the snapshot's own observation
  time and timeframe, and each analysis time against the newest closed M5 candle.
- Each scan writes its own symbol table (`scan1_symbols.txt`, `scan2_symbols.txt`), and the BUY/SELL and
  closed-candle outputs are saved in the evidence folder. Step 12 reviews that folder for private data before
  anything is shared.

Unchanged from the corrective checkpoint: setups follow their zones through group changes and never resurrect
(H-1); with B and C one touch cycle yields one executable setup (M-2), so same-zone duplicate ENTRY_READY plans
are expected to be **none for every profile**; live 500-candle windows disclose `setup_walk_note`; a stale local
`*.example.yaml` stops with a migration message; the holdout registry is never touched by these live commands.

---

## 0. Before you start
- Use a weekday during liquid hours, so that quotes are fresh. The London/New York overlap is ideal.
- The MT5 terminal is running, connected and logged in. MASI attaches to it and never passes credentials.
- Python 3.12 or 3.13 and Git are installed.
- If you have set `MASI_HOME` or `MASI_CONFIG_DIR` globally, step 2 overrides them for this session only.
  Otherwise the clone could read your private repository's config and state.
- Use a **new, empty** validation folder. Do not reuse evidence from an earlier commit.

## 1. Separate clone; verify the commit
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # this PowerShell window only
$Root  = Join-Path $env:USERPROFILE "masi-validation-9aa47cc"
$Repo  = "$Root\repo"; $Ev = "$Root\evidence"; $Scan1 = "$Root\scan1"; $Scan2 = "$Root\scan2"
New-Item -ItemType Directory -Force $Root, $Ev, $Scan1, $Scan2 | Out-Null
$Blockers = [System.Collections.Generic.List[string]]::new()
function Block($msg) { $Blockers.Add($msg); Write-Host "BLOCKER: $msg" -ForegroundColor Red }

git clone --branch feature/phase-4.1-opportunity-calibration https://github.com/mhakimzakaria-collab/mt5-trading-skills.git $Repo
Set-Location $Repo
git log -1 --format="%H %s"
git merge-base --is-ancestor 9aa47cc HEAD;                          if ($LASTEXITCODE) { Block "9aa47cc is not an ancestor of HEAD" }
git diff --quiet 9aa47cc HEAD -- src tests scripts pyproject.toml;   if ($LASTEXITCODE) { Block "code differs from 9aa47cc" }
git status --short                                                   # expect no output
git tag --list v0.4.0-alpha                                          # expect v0.4.0-alpha (one test needs it)
```

## 2. Isolated environment
```powershell
py -3.13 -m venv .venv                  # or: py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
$env:MASI_HOME        = $Repo
$env:MASI_CONFIG_DIR  = "$Repo\config"
$env:PYTHONIOENCODING = "utf-8"
python -m pip install --upgrade pip
python -m pip install -e ".[live]"
python --version | Tee-Object "$Ev\python_version.txt"
masi init-config --dir $env:MASI_CONFIG_DIR
```
**Config.** The packaged defaults are complete: `read_balance: true`, 15 % cost-to-stop, the risk defaults and
`setup.exhausted_entry_anchor: false`. If your broker needs symbol overrides, copy **only** your user override
file (`engine.yaml`, and `risk.yaml` if you have one) into `$Repo\config\`. They are gitignored.
- **Do not copy any `*.example.yaml`** from elsewhere, and do not copy `state\`.
- A `config warning: ... plan.max_chase_atr is deprecated` means: move that value to `setup.pullback_limit_max_atr`.
- Do not set `setup.exhausted_entry_anchor: true`; it is experimental and not approved.

## 3. Offline checks (blockers if they fail)
```powershell
cmd /c "python -m unittest discover -s tests -t . > $Ev\tests.txt 2>&1"
if ($LASTEXITCODE) { Block "test suite failed (exit $LASTEXITCODE): see tests.txt" }
Get-Content "$Ev\tests.txt" -Tail 3      # expect: Ran 401 tests ... OK (skipped=1)
cmd /c "masi safety > $Ev\safety.json"
$s = Get-Content "$Ev\safety.json" -Raw | ConvertFrom-Json
"order_send","order_check","orders_get","positions_get" | ForEach-Object {
  if ($_ -notin $s.explicitly_denied) { Block "$_ is not explicitly denied" } else { "$_ denied" } }
masi --help | Select-Object -First 3     # expect "never trades"
```
**Stop here if `$Blockers` is not empty.**

## 4. Scan 1: one live snapshot, all 14 instruments, read-only
```powershell
masi clock                               # keep local: shows the broker server
masi market
$Run1 = (Get-Content "$Repo\runs\LATEST").Trim()
cmd /c "masi verify-snapshot $Run1 > $Ev\scan1_verify.json"
if ($LASTEXITCODE) { Block "scan 1 snapshot $Run1 failed verify-snapshot" }
$m = Get-Content "$Repo\runs\$Run1\market.json" -Raw | ConvertFrom-Json
$m.symbols | Select-Object canonical, broker_symbol, @{n='resolution';e={$_.resolution.status}},
  @{n='method';e={$_.resolution.method}}, availability, @{n='limits';e={$_.unavailable_reasons -join ','}} |
  Format-Table -AutoSize | Out-String -Width 200 | Tee-Object "$Ev\scan1_symbols.txt"
```
If any of the 14 instruments (XAUUSD, XAGUSD, EURUSD, GBPUSD, USDJPY, AUDUSD, USDCHF, USDCAD, NAS100, US30,
SPX500, GER40, WTI, BRENT) does not resolve, note it; a `broker_symbol_overrides` entry in `config\engine.yaml`
fixes an alias. Then repeat step 4.

## 5. Scan 1: three profiles × two modes on the same snapshot
```powershell
$codes = foreach ($p in "A1","B","C") { foreach ($md in "intelligence","account") {
  cmd /c "masi scalp --provider snapshot --source $Run1 --profile $p --mode $md --json > $Scan1\scalp_${p}_${md}.json 2> $Scan1\err_${p}_${md}.txt"
  if ($LASTEXITCODE) { Block "scan 1 $p/$md exit $LASTEXITCODE" }
  "{0}/{1}: exit {2}" -f $p, $md, $LASTEXITCODE } }
$codes | Tee-Object "$Ev\scan1_exit_codes.txt"
masi scalp --provider snapshot --source $Run1 --profile A1 --mode intelligence | Out-File -Encoding utf8 "$Scan1\view_A1.txt"
```
- Profile C walks the last 500 closed M1 candles; without M1 data it falls back to M5 and says so.
- `err_*.txt` and `view_A1.txt` stay in the scan folder (they may contain local paths or prices).

## 6. Scan 1: sanitized comparison report
The script only reads JSON and never imports MetaTrader5.
```powershell
python scripts\live_compare.py $Scan1 "$Ev\report_scan1.md"
if ($LASTEXITCODE) { Block "live_compare scan 1 exit $LASTEXITCODE" }
```
- **What it copies:** a whitelist of technical fields per symbol and per profile/mode (setup ID truncated, entry
  type, `dup of`, states, order type, direction, touches, rejections, failed checks, cost share of SL, net R:R,
  primary reason).
- **What it never reads:** balances, money amounts, lots, server, company or login.
- **Safety net:** it writes nothing if it finds e-mail addresses, Windows or home paths or long digit runs.

Consistency sections: a **single snapshot hash**; **mode consistency** (technical setups identical between
modes); **same-zone duplicates** (expected: none, for every profile); **setup-walk disclosures**.

## 7. Scan 1: BUY/SELL convention check (saved to evidence)
BUY orders are placed at level + spread (ask side), rounded up to the next tick; SELL orders at the level (bid
side). The check allows the tick rounding (less than one spread) for BUY and requires equality for SELL.
```powershell
$bs = foreach ($f in "$Scan1\scalp_A1_account.json","$Scan1\scalp_B_account.json","$Scan1\scalp_C_account.json") {
  (Get-Content $f -Raw | ConvertFrom-Json).symbols | ForEach-Object { $sym = $_.canonical
    $_.plans | Where-Object { $_.execution.entry_order_price } | ForEach-Object {
      $sp = [double]$_.execution.spread_reference
      $buy = $_.side -eq "DEMAND"           # DEMAND = BUY side, SUPPLY = SELL side ("direction" is the decision, e.g. WAIT)
      $dv = if ($buy) { $_.execution.entry_order_price - ($_.entry.price + $sp) } else { $_.execution.entry_order_price - $_.entry.price }
      $ok = if ($buy) { ($dv -ge -1e-9) -and ($dv -lt [math]::Max($sp, 1e-6)) } else { [math]::Abs($dv) -lt 1e-9 }
      "{0} {1} {2} {3} {4} level={5} order={6} spread={7} touched_zone={8} ok={9}" -f (Split-Path $f -Leaf), $sym,
        $(if ($buy) {"BUY"} else {"SELL"}), $_.lifecycle_state, $_.entry.price, $_.execution.entry_order_price, $_.execution.spread_reference,
        $_.setup.touched_zone_id, $ok } } }
if (-not $bs) { $bs = "no plan with an executable order price in this scan (not a failure)" }
$bs | Tee-Object "$Ev\scan1_buy_sell.txt"
```
Any line ending in `ok=False` must be explained before acceptance.

## 8. Scan 1: closed-candle check (blocker if it fails)
A timestamp divisible by 300 does not prove that a candle closed. The script compares every candle's close
(`open + timeframe`) with the snapshot's observation time (the verified server time at which the quote was read),
checks that only the newest candle per timeframe is forming, and checks each scalp output's analysis time against
the newest closed M5 candle and the snapshot hash. A candle that closed during the fetch (seconds after the quote
read) is reported as a NOTE, within a 120-second tolerance.
```powershell
python scripts\check_snapshot_candles.py "$Repo\runs\$Run1\snapshot.json" $Scan1 --out "$Ev\scan1_closed_candles.txt"
if ($LASTEXITCODE) { Block "scan 1 closed-candle check failed (exit $LASTEXITCODE)" }
```
The output contains only canonical symbols, timeframes, counts and server timestamps.

## 9. Scan 2 after 10 to 15 minutes (consecutive-scan continuity, checks H-1 on live data)
```powershell
Start-Sleep -Seconds 720
masi market
$Run2 = (Get-Content "$Repo\runs\LATEST").Trim()
if ($Run2 -eq $Run1) { Block "scan 2 did not create a new snapshot" }
cmd /c "masi verify-snapshot $Run2 > $Ev\scan2_verify.json"
if ($LASTEXITCODE) { Block "scan 2 snapshot $Run2 failed verify-snapshot" }
$m2 = Get-Content "$Repo\runs\$Run2\market.json" -Raw | ConvertFrom-Json
$m2.symbols | Select-Object canonical, broker_symbol, @{n='resolution';e={$_.resolution.status}},
  @{n='method';e={$_.resolution.method}}, availability, @{n='limits';e={$_.unavailable_reasons -join ','}} |
  Format-Table -AutoSize | Out-String -Width 200 | Tee-Object "$Ev\scan2_symbols.txt"
$codes2 = foreach ($p in "A1","B","C") { foreach ($md in "intelligence","account") {
  cmd /c "masi scalp --provider snapshot --source $Run2 --profile $p --mode $md --json > $Scan2\scalp_${p}_${md}.json 2> $Scan2\err_${p}_${md}.txt"
  if ($LASTEXITCODE) { Block "scan 2 $p/$md exit $LASTEXITCODE" }
  "{0}/{1}: exit {2}" -f $p, $md, $LASTEXITCODE } }
$codes2 | Tee-Object "$Ev\scan2_exit_codes.txt"
python scripts\live_compare.py $Scan2 "$Ev\report_scan2.md" --previous $Scan1
if ($LASTEXITCODE) { Block "live_compare scan 2 exit $LASTEXITCODE" }
python scripts\check_snapshot_candles.py "$Repo\runs\$Run2\snapshot.json" $Scan2 --out "$Ev\scan2_closed_candles.txt"
if ($LASTEXITCODE) { Block "scan 2 closed-candle check failed (exit $LASTEXITCODE)" }
```
Repeat step 7 with `$Scan1` replaced by `$Scan2` and the output file `scan2_buy_sell.txt`.

The "Consecutive-scan continuity" section of `report_scan2.md` must show:
- **Resurrections: none.** A CONSUMED, EXPIRED or INVALIDATED setup must not reappear in a live state.
- Live setups keep their ID.
- "New setups on zones of a consumed setup" is a review list. Such a setup is legitimate only if price moved
  away by at least `rearm_atr` between the scans, and (Type 2) it starts at its own first touch on its own
  touched zone.

## 10. Optional: Profile A baseline (v0.4.0-alpha) on the same snapshot
```powershell
python scripts\baseline_compare.py --snapshot "$Repo\runs\$Run1\snapshot.json" --json "$Scan1\baseline_compare.json"
```
Keep `baseline_compare.json` local: it holds prices and is not sanitized.

## 11. Record blockers and the commit
```powershell
git -C $Repo rev-parse HEAD | Out-File -Encoding utf8 "$Ev\commit.txt"
if ($Blockers.Count) { $Blockers | Out-File -Encoding utf8 "$Ev\BLOCKERS.txt"; "VALIDATION BLOCKED: $($Blockers.Count) blocker(s)" }
else { "no blockers" | Out-File -Encoding utf8 "$Ev\BLOCKERS.txt"; "no blockers" }
```
Validation cannot be accepted while `BLOCKERS.txt` lists anything.

## 12. Privacy review of the evidence folder (before sharing)
```powershell
Get-ChildItem $Ev | Select-Object Name, Length
$pat = '[\w.+-]+@[\w-]+\.[\w.]+|[A-Za-z]:\\Users\\|/home/|\b\d{7,}\b|balance|equity|company|login'
Select-String -Path "$Ev\*" -Pattern $pat | Select-Object Filename, LineNumber, Line
```
- Expected matches: none, except long digit runs that are server timestamps in `*_closed_candles.txt` and
  `*_verify.json` (10 digits, starting 17…), and the snapshot hashes. Review every other match; remove or redact
  it before sharing.
- The folder must contain only the files listed in step 13.

## 13. What to send back for review
- `report_scan1.md`, `report_scan2.md`
- `scan1_closed_candles.txt`, `scan2_closed_candles.txt`, `scan1_buy_sell.txt`, `scan2_buy_sell.txt`
- `scan1_symbols.txt`, `scan2_symbols.txt`, `scan1_exit_codes.txt`, `scan2_exit_codes.txt`
- `scan1_verify.json`, `scan2_verify.json`, `tests.txt`, `safety.json`, `python_version.txt`, `commit.txt`,
  `BLOCKERS.txt`

Never send `snapshot.json`, `market.json`, `runs\`, `state\`, `config\*.yaml`, raw `scalp_*.json`, `err_*.txt`,
`view_*.txt`, the `masi clock` output or `baseline_compare.json`.

## 14. Clean-up
```powershell
deactivate
Remove-Item Env:\MASI_HOME, Env:\MASI_CONFIG_DIR, Env:\PYTHONIOENCODING
```
You can delete `$Root` afterwards. Your private development repository was never touched.

## Recording results (do not pre-fill)
| item | result |
|---|---|
| commit check (`9aa47cc` ancestor, code identical) | _pending_ |
| 401 tests on Windows (skipped=1) | _pending_ |
| `BLOCKERS.txt` says "no blockers" | _pending_ |
| 14/14 instruments resolved (both scans) | _pending_ |
| both snapshots verify; 12/12 runs exit 0; single snapshot hash per scan | _pending_ |
| closed-candle check PASS (both scans) | _pending_ |
| BUY/SELL order prices consistent (`ok=True`) | _pending_ |
| technical setups identical between modes (A1/B/C) | _pending_ |
| no same-zone duplicate ENTRY_READY (A1, B, C) | _pending_ |
| consecutive scans: no consumed/expired setup resurrected | _pending_ |
| setup-walk disclosures reviewed | _pending_ |
| evidence folder privacy review done | _pending_ |
| no order, modify or cancel call attempted (`masi safety`) | _pending_ |
