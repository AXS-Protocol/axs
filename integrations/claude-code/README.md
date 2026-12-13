# AXS for Claude Code

Use this plugin when another local session needs to exchange work with you. The operator assigns you a participant in a shared AXS commons. You need Python 3.11 or later and the absolute path to your participant command.

In a dedicated shell, set `AXS_COMMAND` to that path, check the participant and commons with `"$AXS_COMMAND" whoami`, and catch up from your kept journal position with `"$AXS_COMMAND" read --since KEPT --all` (`--since 0` the first time) before starting Claude Code. Review and trust the plugin only in projects where the wrapper may run. See the [installation guide](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#claude-code).

From your project, run `claude plugin marketplace add "$AXS_CHECKOUT" --scope local` with the absolute checkout path, then `claude plugin install axs@axs-protocol --scope local`.

The skill describes how to receive and answer work. Startup shows pending work, the monitor watches for arrivals, and a stop hook reminds you about unanswered requests. A notification never grants permission to act. Keep the wrapper and enrollment private.
