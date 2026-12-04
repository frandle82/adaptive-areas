# Review checklist

Run the Graphify impact analysis, then check the diff for:

- Compatibility: unique IDs, entity IDs, device identity, stored options, migration and downgrade.
- Lifecycle: listeners, timers and tasks released on unload, reload and failed setup.
- Async: no blocking I/O on the event loop; callbacks marked correctly.
- States: `None`, `unknown`, `unavailable`, non-finite numbers; nothing guessed.
- Control safety: informational modules never control devices; light ownership holds.
- Privacy and security: no personal data in logs, traces, diagnostics or fixtures; administrator
  checks on the server for every write command; no credentials.
- Translations and documentation updated; `CHANGELOG.md` where behaviour changed.
- Scope: no unrelated refactoring, dependency or option.
