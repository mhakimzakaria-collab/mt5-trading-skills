# MASI Claude skills (planned, Phase 6)

Project-specific Claude Code skills live in this folder, so they travel with the repository: local clones, Claude Code on the web / cloud sessions, and other machines all get the same skills.

**Status:** no skills are implemented yet. The slash commands below are **planned** and must not be advertised as available until they exist and are tested.

| Planned skill | Purpose | Backing CLI |
|---|---|---|
| `mt5-scan` | rank instruments by Asset Behaviour Score (Phase 5) and current opportunities | `masi scan` (planned) |
| `mt5-scalp` | full multi-timeframe trade plan for one symbol or the universe | `masi scalp` |
| `mt5-snd` | supply & demand zones with candle evidence | `masi snd` |
| `mt5-snr` | support & resistance levels | `masi analyze` |

## Convention
- One folder per skill: `.claude/skills/<name>/SKILL.md`, with front-matter `name` and `description` (including trigger phrases).
- Skills **orchestrate the `masi` CLI** and explain its JSON. They must not reimplement analysis logic.
- Skills must state that MASI is read-only, never place orders, never request credentials, and present scores as rankings, not probabilities.
- In environments without MetaTrader 5, skills must use the offline providers (`--provider synthetic|csv|snapshot`) and say so.
- Keep secrets, account data and local paths out of skill files.
