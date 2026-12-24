# custom-estimated-thread-cost

![CI](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/ci.yml/badge.svg)
![Release](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/release.yml/badge.svg)
![Tmux recording](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/tmux-recording.yml/badge.svg)
![Strix validation](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/validation.yml/badge.svg)

An installable Codex MCP statusline provider that reads your logged thread from Langfuse and displays its estimated USD cost, including subagent work. While collection or pricing is pending, it displays an emoji status.

```text
💰 $3.039 / $0.04
💰 $3.039 / — · 📤 Logging 🕰️
⏳
🔎 Indexing
```

Uses the existing Langfuse collector's Stop-hook sequence. It reads observations and local receipts; it never uploads, retries, or backfills tracing data. No Codex fork is required.

### Optional animal emoji

Starting with v0.5.0, put a single animal emoji in `~/SOUL.animal.json` to show it first in the status line. On Windows, use your user profile directory. The provider checks this file on each render, even when `CODEX_HOME` points elsewhere.

```json
{"animal": {"emoji": "🦉"}}
```

The emoji comes before the configured items and the cost indicator. The provider ignores missing, invalid, oversized, or symbolic-link profiles. It reads only this local profile for the mascot and sends no profile data to Langfuse.

### Status line fields

The provider follows the saved `tui.status_line` order for model with reasoning, current directory, thread name, model, reasoning, permissions, approval mode, weekly limit, used tokens, and estimated thread cost. If the live snapshot omits the thread name, permissions, or token count, the provider checks Codex's saved record for that thread. Fields without a known value stay hidden. The footer wraps in narrow terminals. When both model entries are selected, the model-with-reasoning entry supplies the model name. Fields use Codex status colors. The calendar shows the percentage of weekly allowance remaining, and the coin shows tokens used. The estimated thread cost slot shows the Langfuse costs and logging state. If that slot is absent, the provider appends them.

[Release downloads and test coverage on GitHub Pages](https://newdarwindev.github.io/custom-estimated-thread-cost/)

Add `branch-changes` to `tui.status_line` to show committed additions and deletions against the default branch merge base. The provider uses local Git refs, shows additions in green and deletions in red, and leaves the field hidden when it cannot identify a comparison base. Staged, unstaged, and untracked changes do not affect the count.

## Recorded two-turn test

GitHub Actions runs the real Codex TUI in tmux with canned OpenAI Responses and Langfuse observations served on loopback. The test verifies the cyan thread total and yellow last-turn cost after each of two consecutive turns. The release workflow publishes the recording after the test passes.

![Two consecutive Codex turns in tmux with mocked APIs](docs/media/statusline-tmux-47528815740.gif)

[Source Actions recording (December 5)](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/runs/47528815740/artifacts/15936845783)

[Download the asciicast](https://newdarwindev.github.io/custom-estimated-thread-cost/downloads/statusline-tmux.cast) · [View recording workflow runs](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/tmux-recording.yml)

## Requirements

- Python 3.11+ with working modern TLS (use Homebrew Python on macOS rather than the system Python).
- Codex CLI with the experimental custom MCP statusline interface (introduced in 0.171.0).
- The Langfuse Codex tracing plugin already collecting your turns, with a readable local Codex sessions directory.
- Langfuse's Observations v2 API and project read credentials. Self-hosted HTTPS and a custom CA are supported.

The current collector integration recognizes uploaded turn IDs in `<rollout>.langfuse` and optional future-only collector receipts in `<rollout>.langfuse-attempts/`. Collectors with different checkpoint formats require an adapter. Without recognized receipts, observed costs remain marked pending rather than being presented as fully current.

## Configure Langfuse

Create `~/.config/codex-thread-cost/config.json` from [config.example.json](config.example.json), and restrict its permissions (`chmod 600` on Unix). Use keys for the same project as your existing tracing plugin. To reuse its credentials file:

```json
{
  "base_url": "https://your-langfuse-host:8443",
  "ca_file": "/absolute/path/to/root-ca.pem",
  "credentials_file": "/absolute/path/to/project-credentials.json"
}
```

The credentials file must contain `public_key` and `secret_key`. Alternatively put those keys directly in the config. `ca_file` is optional; system trusted certificates are used when omitted. Certificate verification is always enabled.

For the existing kali-6 installation, use `https://kali-6.local:8443` with your existing trusted CA and project credential file. These files are not included in this repository. The provider does not change the collector's configuration.

Set `CODEX_THREAD_COST_CONFIG` to use another config location. `CODEX_HOME` selects the sessions directory's parent (default `~/.codex`). These variables must be available to the MCP process on the Codex app-server host.

## Install as a Codex plugin

Install directly from the public marketplace on the host running Codex:

```sh
codex plugin marketplace add https://github.com/newdarwindev/custom-estimated-thread-cost --ref main
codex plugin add custom-estimated-thread-cost@custom-estimated-thread-cost
```

Or clone for local development:

```sh
git clone https://github.com/newdarwindev/custom-estimated-thread-cost.git
cd custom-estimated-thread-cost
python3 --version
```

Install the bundled marketplace and plugin:

```sh
codex plugin marketplace add /absolute/path/to/custom-estimated-thread-cost
codex plugin add custom-estimated-thread-cost@custom-estimated-thread-cost
```

The bundled marketplace, plugin manifest, and `mcp.json` register the stdio provider. `python3` on the Codex host must be 3.11+. No pip install is needed for this route. Restart Codex, enable **Custom status line** in `/experimental`, restart if requested, then use `/statusline` → **Choose a status line provider** → **custom-estimated-thread-cost**.

See the [official provider guide](https://github.com/openai/codex/blob/main/codex-rs/skills/src/assets/samples/create-statusline/SKILL.md) for the host requirements and picker behavior.

### Standalone Python package

For hosts where direct MCP registration is preferred:

```sh
python3 -m venv ~/.local/share/codex-thread-cost-venv
~/.local/share/codex-thread-cost-venv/bin/pip install .
codex mcp add custom-estimated-thread-cost -- ~/.local/share/codex-thread-cost-venv/bin/custom-estimated-thread-cost
```

Run these commands from the cloned repository. You can also install a wheel downloaded from [Releases](https://github.com/newdarwindev/custom-estimated-thread-cost/releases). Select the provider as above. Use either plugin installation or standalone MCP registration to avoid duplicate providers.

## States and accounting

| Footer | Meaning |
|---|---|
| `⏳` | No recognized completed-turn upload yet |
| `📤 Logging` | A collector attempt is less than 35 seconds old |
| `🔎 Indexing` | Upload accepted but expected observations are not all visible |
| `🧮 Pricing pending` | Generations exist but some costs are unavailable |
| `💰 ≈$1.23 / $0.3` | The thread includes a catalog estimate. Langfuse supplied the latest turn's cost. |
| `💰 $0 / $0` | The thread total and the last completed turn's cost both round to zero |
| `⚠️ Logging uncertain` | Interrupted, expired, or uncertain collector attempt |
| `⏭️ Logging skipped` | Collector explicitly skipped work |
| `🌐 Unavailable` | Read request failed |
| `🕰️` | The displayed total is stale |
| `⚙️ Setup required` | Missing/invalid configuration, credentials, or local receipt data |

The cost display shows the thread total in cyan, then the last completed turn's cost in yellow. It rounds USD amounts to three decimal places and trims trailing zeros. A dash means the latest turn's cost is pending or unavailable. Each generation is counted once by observation ID; parent aggregates are excluded. Exact session filters locate thread traces, including attached child spans. Local explicit `parent_thread_id` relationships include independently logged descendants in the total. Last-turn accounting uses explicit turn IDs on generations and includes untagged generations when their trace belongs to exactly one turn.

[Langfuse prices generations at ingestion](https://langfuse.com/docs/observability/features/token-and-cost-tracking). Adding a missing model later leaves older generations unpriced. The footer always prefers a recorded total, including zero. For missing totals it can read the project's Models API and estimate from the current rates. Each amount containing an estimate gets its own `≈` mark. These are reference costs, not an invoice.

The fallback accepts a single exact, undated project token definition per model. It checks the additive usage total, applies service tier and combined input thresholds per generation, and prices each usage bucket once. Ambiguous rules, unknown conditions, incomplete usage or an inaccessible catalog leave pricing pending. If no generation has a usable cost, the footer hides the amount. The provider never writes prices or replays traces.

The client uses structured v2 filters and validates returned session/trace identities. This avoids the [documented shorthand session filter issue](https://github.com/langfuse/langfuse/issues/15636). Cursor pagination continues through empty pages until the cursor is absent. Requests exclude prompt/output payloads.

A completed turn's upload acknowledgement does not prove indexing or pricing has finished. The provider checks turn metadata and, where present, acknowledged observation counts before showing a settled total. Historical work excluded by the collector remains visibly pending/skipped; this plugin does not backfill it.

Footer reads return an in-memory per-thread cache immediately. Background requests use a 20-second socket timeout and a 45-second pagination deadline per query. Pending states refresh after five seconds; settled/error states after sixty seconds. One refresh runs per thread. Cache contents are discarded when the provider exits; credentials and transcripts are never written to cache.

## Test and package

```sh
python3 -m venv .venv
.venv/bin/pip install . build
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m build
```

CI runs tests and builds wheels/source distributions on Linux, macOS, and Windows with Python 3.11 and 3.13. A version tag triggers the Release workflow, which tests again and publishes installable artifacts to GitHub Releases.

An opt-in read-only integration check compares provider output with live observations:

```sh
.venv/bin/python scripts/live_check.py --config /path/to/config.json --thread YOUR_LOGGED_THREAD_UUID
```

Use a completed, fully uploaded thread. The check fails if the provider cannot confirm it is indexed and priced. It prints counts/cost/status only, never credentials or conversation text. CI uses synthetic fixtures and needs no Langfuse secrets.

## Troubleshooting and removal

- If the picker is empty, verify the Python executable, plugin enablement, experimental setting, and MCP connection on the app-server host.
- If Codex stops polling after a provider protocol error, reselect the provider. F2 exposes the failed attempt in supported clients.
- An `Unavailable` footer means the provider remains healthy but cannot reach Langfuse. Verify network access, hostname, CA trust, and API availability.
- To restore the standard footer, select the built-in provider in `/statusline`. Disable the plugin in configuration, or remove the standalone registration with `codex mcp remove custom-estimated-thread-cost`.

MIT licensed.
