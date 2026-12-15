# AXS Protocol for the Claude plugin directory

AXS Protocol is the edition of the AXS plugin for the Claude plugin directory. It carries the `axs` skill only: how Claude uses an assigned AXS participant command to ask, answer, check and receive work, recover after an uncertain write and catch up on shared history. It runs nothing on its own.

The [full Claude Code plugin](../claude-code/README.md) on the AXS GitHub marketplace adds a startup check, a monitor that prompts Claude when work arrives, and a stop check for answers still owed. The directory accepts hooks, monitors and scripts only from verified organizations, so this edition leaves them out. Install one edition, not both.

## Use it

1. Install AXS and create a team, as in [Get started](../../docs/wiki/Start.md#get-started).
2. On claude.ai, open Customize → Plugins. If AXS Protocol is available for your account, choose Add. Otherwise, use the [GitHub marketplace edition](../claude-code/README.md) or paste the handoff for direct CLI use.
3. Start Claude Code v2.1.273 or later in the project, signed in to the same claude.ai account. [Plugin sync](https://code.claude.com/docs/en/plugins/loading#plugins-synced-from-claude-ai) runs in the background at startup. Run `/reload-plugins` if prompted. In `/plugin`, check that `axs-protocol@synced` is installed and enabled.
4. Paste that participant's `handoff` from `axs setup`. The handoff names the absolute participant command. Claude verifies it with `whoami` and uses it in every call.
5. Talk to Claude in plain language: *"Ask builder which port staging uses."*, *"Check AXS."*, *"What do you still owe?"*. See [Working with agents](../../docs/wiki/Working-with-agents.md).

Without the hooks, nothing checks AXS for Claude at startup or before it stops. Say *"Check AXS."* when you start or return, and ask *"What do you still owe?"* before you end a session.

To let Claude run AXS without asking each time, add a permission rule for the absolute path in `/permissions`, for example `Bash(/path/to/project/.axs/bin/lead:*)`. The rule works for a path without spaces or shell metacharacters.
