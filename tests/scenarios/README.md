# Command scenarios

Run `python3 -I -B tools/ci/scenarios.py` from the repository root.
Each test creates a private commons and runs commands in separate processes.
The numbered modules exercise the indicated guarantees in the draft within
the command subset in the [README](../../README.md). The harness checks
JSON framing, exit codes and vocabulary, recomputes the chain and record
hashes independently, and reads the store in read-only mode.

To test an installed distribution, use a disposable copy of this tree, move
`src` outside that copy, and run the same command with the installed Python
and `AXS_SCENARIOS_INSTALLED=1`. The harness refuses an ambiguous source tree.
