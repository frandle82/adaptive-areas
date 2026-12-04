# Browser and visual verification

Commands and limits: `tests/frontend/README.md` and `docs/TESTING.md` ("Frontend browser harness").

```bash
node tests/frontend/run.mjs          # regression checks
node tests/frontend/cold-start.mjs   # real loader, element created before its definition
```

- A changed WebSocket contract needs new fixtures from the real backend (see the README).
- An intended payload change needs `--write-payload-fixtures`, a diff review and the backend tests.
- On macOS wrap long runs in `caffeinate -i`.

The harness does not run the real Home Assistant frontend or theme engine. Check by eye where an
instance is available, otherwise list these as not verified:

- widths of about 390, 768 and 1280 px without horizontal page scrolling;
- light, dark and a custom theme;
- keyboard operation and visible focus; state conveyed by text or icon, not colour alone;
- touch targets of at least 44 px; reduced motion;
- long names, German and English texts, administrator and non-administrator.
