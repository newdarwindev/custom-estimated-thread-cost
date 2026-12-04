# Repository guidelines

Use Python 3.11 or newer. Runtime code uses only the standard library.
Run `python -m pip install .` and `python -m unittest discover -s tests -v`.
Never commit Langfuse credentials, transcript content, or local cache data.
The provider is read-only: do not upload or replay collector work.

## Active workflows

![CI](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/ci.yml/badge.svg) [CI](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/ci.yml)
![Release](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/release.yml/badge.svg) [Release](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/release.yml)
![Tmux recording](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/tmux-recording.yml/badge.svg) [Tmux recording](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/tmux-recording.yml)
![Strix validation](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/validation.yml/badge.svg) [Strix validation](https://github.com/newdarwindev/custom-estimated-thread-cost/actions/workflows/validation.yml)
