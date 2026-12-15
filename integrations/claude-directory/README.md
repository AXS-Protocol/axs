# AXS Protocol for the Claude plugin directory

AXS Protocol is the edition of the AXS plugin for the Claude plugin directory. It carries the `axs` skill only: how Claude uses an assigned AXS participant command to ask, answer, check and receive work, recover after an uncertain write and catch up on shared history. It runs nothing on its own.

The [full Claude Code plugin](../claude-code/README.md) on the AXS GitHub marketplace adds a startup check, a monitor that prompts Claude when work arrives, and a stop check for answers still owed. The directory accepts hooks, monitors and scripts only from verified organizations, so this edition leaves them out. Install one edition, not both.

## Use it

1. Follow step 1 of [Get started](../../docs/wiki/Start.md#get-started) to install AXS and create a team.
2. On claude.ai, open Customize → Plugins. If AXS Protocol is available for your account, choose Add. If it is unavailable, follow [step 2 of Get started](../../docs/wiki/Start.md#2-start-each-agent-in-its-own-terminal) for the full marketplace plugin instead.
3. **Directory edition only.** Start Claude Code v2.1.273 or later in the project, signed in to the same claude.ai account. [Plugin sync](https://code.claude.com/docs/en/plugins/loading#plugins-synced-from-claude-ai) runs in the background at startup. Run `/reload-plugins` if prompted. In `/plugin`, check that `axs-protocol@synced` is installed and enabled. Look for the `axs-protocol:axs` skill. If sync fails, disable this edition and use the marketplace plugin from step 2 instead.
4. Paste the participant's `handoff` from `axs setup`. Claude uses the assigned absolute command in every call. Ask Claude to verify the participant and commons ID with `whoami`. Stop on a mismatch. For an existing team, [catch up on shared history](../../docs/wiki/Working-with-agents.md#returning-to-a-team) before checking direct work.
5. Talk to Claude in plain language: *"Ask builder which port staging uses."*, *"Check AXS."*, *"What do you still owe?"*. See [Working with agents](../../docs/wiki/Working-with-agents.md).

This skill has no automatic checks. Ask Claude to check AXS on a fresh team. On return, say *"Verify my participant, catch up on shared history, then check AXS."* Before ending, ask *"What do you still owe?"*

To let Claude run AXS without asking each time, add a permission rule for the absolute path in `/permissions`, for example `Bash(/path/to/project/.axs/bin/lead:*)`. The rule works for a path without spaces or shell metacharacters.
