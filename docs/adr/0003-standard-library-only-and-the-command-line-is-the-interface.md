# ADR 0003: Standard library only, and the command line is the interface

Status: accepted; record 0009 adds one exception. Decision authority: architecture owner. Date: 2026-12-12.

The package imports nothing outside the Python standard library, on every supported version. An agent session uses AXS by running one command through its own shell tool and reading one JSON object and an exit status. A command that was understood has exactly three endings (success or not yet; a typed refusal that changed nothing; a failure that says whether anything was committed), and a command line that is wrong ends as a usage error. The exit status says which.

The command line was chosen over a tool server because every agent runtime can already run a command, because a command leaves a trace a person can repeat by hand, and because a session's identity then comes from how it was started and not from a configuration file that two sessions in one project share. A tool server would repeat the same commands as tool definitions that cost context in every session.

A participant command takes one path, its enrollment file. The wrapper the session was handed supplies it through `AXS_ENROLLMENT`, and `--enrollment`, if given, wins; AXS does not defend against a participant that names another enrollment on purpose (record 0001). Every file a participant names, a body or an artifact, is a name in the caller's `outgoing` folder, never a path. Arguments and environment values are supplied by a model and are treated as untrusted; they are confined in code, never by convention.

This rules out: a runtime dependency of any kind, a plugin that carries its own copy of the program (there is one install, so that one version writes to a commons), and an interface that only one agent runtime can use. Development tools (the type checker, the formatter, the linter, the model checker) are not dependencies of the package; they are pinned where they are fetched: a Python tool by a lock file with hashes, a downloaded binary by its version and its SHA-256.

What would reopen this: a runtime that cannot run a command at all, or a measured cost of process start-up that real use cannot bear.
