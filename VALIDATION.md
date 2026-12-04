# Release validation

Version 0.1.0 was checked with Python 3.13 and Codex CLI 0.173.0 on macOS.

- Fourteen automated tests cover receipt lifecycle, expired attempts, skipped uploads, missing prices, zero costs, indexing, generation deduplication, nested descendant totals, pagination through empty pages, repeated-cursor failure, foreign-session rejection, MCP stdio parsing, and stale values after a backend failure.
- Runtime coverage is 82%; lint and formatting checks pass. CI enforces at least 80% coverage and builds distributions on Python 3.11/3.13 across Linux, macOS, and Windows.
- An opt-in read-only check against the existing kali-6 collector's completed thread found 130 unique observations. The independently fetched generation total and provider total agreed; the provider returned the ready state and a four-decimal USD amount. No new traces were exported by the provider.
- The wheel was installed into a fresh environment outside the checkout and passed discovery/resource-read protocol checks.
- The packaged source was installed as a marketplace plugin in an isolated Codex home. Codex reported the plugin enabled and resolved its MCP entrypoint to the cached package path.
- Installation directly from the public GitHub marketplace was also verified in a separate isolated Codex home.

The tests do not automate the interactive TUI picker. Enable the experimental custom statusline setting and select the provider as described in the README. Live Langfuse checks are opt-in and are not run in public CI.
