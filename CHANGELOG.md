# Changelog

## 2.1.0 · Windows · 2026-12-13

- Added task-aware subagent guidance, preferred model settings and read routing with a direct-read override.
- Added context warnings, repeated interruption notices and a second recovery snapshot for plugin switching.
- Added opt-in local Markdown archives, external collaboration guidance and experimental threshold-based native compaction.
- Added Windows CI and isolation tests for settings, privacy, concurrency and hook behavior.

## 2.0.1 · Windows preview · 2026-12-06

- Three work profiles in the Antigravity MCP App panel.
- Optional global plugin switching in Lite with restoration, durable recovery records and concurrent-write detection.
- Persistent settings in the AGY data directory and UTF-8 on the Windows launcher.
- Restore command for upgrades and removal.
- Per-user Python configuration for desktop environments whose PATH does not contain Python.
- Windows verification with AGY CLI 1.5.25: strict manifest validation, isolated installation, persistence across reinstall in Lite mode, plugin recovery and uninstall. Eight automated tests cover the configuration engine, hooks and MCP transport.
- Antigravity Desktop 2.38.0 verification: panel version, three modes, two selected plugins, single-item restoration and full restoration. The native Antigravity configuration matched the pre-test snapshot after removing the test installation.
