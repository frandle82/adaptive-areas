# Frontend browser harness (test-only)

Tests the shipped panel `custom_components/adaptive_areas/frontend/adaptive-areas-panel.js` in headless Chrome. The panel file is injected unchanged, so the tested code is the released code.

Nothing here is shipped with the integration. No npm packages are needed; the runner uses Node's built-in `WebSocket` and `fetch` (Node 22 or newer) and Chrome's DevTools protocol.

## Run

    # 1. Refresh fixtures from the real backend handlers (only when the WebSocket contract changes)
    ADAPTIVE_AREAS_WRITE_FIXTURES=1 .tox/ha-stable/bin/pytest -q tests/test_frontend_fixtures.py

    # 2. Regression checks (exit code 1 on failure)
    node tests/frontend/run.mjs

    # 2b. One group only, optional screenshots (harness stage, not a real Home Assistant theme)
    AA_SCREENSHOT_DIR=/path/to/dir node tests/frontend/run.mjs --only=controlCenterRegression

    # 3. Baseline measurements as JSON (written next to this file)
    node tests/frontend/run.mjs --measure

    # 4. Cold start regression checks: real loader as module script, element created before its definition
    node tests/frontend/cold-start.mjs

Set `CHROME_BIN` if Chrome is not at `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`; Chromium works the same way (for example `CHROME_BIN=/usr/bin/chromium`).

The runner sets the markup of `harness/index.html` directly with `Page.setDocumentContent` instead of navigating to a `file://` URL, so the browser needs no file access (sandboxed Chromium packages often cannot read files outside their allowed folders). If the page is not ready, the runner stops with the page URL, ready state and body content instead of a bare timeout.

## Visual acceptance with simulated themes

`controlCenterVisual` (in `run.mjs`) opens the Overview, the room details (information with functions closed and open, control, decisions) and the configuration in a simulated Home Assistant **light** and **dark** theme, in English and German, at 195, 240, 320, 360, 390, 768, 1024 and 1280 px (195 and 240 px stand for 200 % and 160 % text zoom on a phone). For each combination it measures: horizontal page scroll, overlapping text, clipped or off-screen text, WCAG AA contrast of every visible text (4.5:1, 3:1 for large text), visible focus rings and invisible buttons. A further check lists every theme variable the panel reads without a fallback and requires it to be set by both themes or defined by the panel.

The theme values (`HA_THEMES`) are realistic Home Assistant defaults set on the document element, as Home Assistant does; the harness forces no colour on the panel. This is a simulation: it is **not** a test in a real Home Assistant instance and says nothing about third-party themes. `AA_SCREENSHOT_DIR=<dir>` writes full-height screenshots (`<view>-<phone|desktop>-<light|dark>-<en|de>.png`); `AA_SHOT_ALL=1` adds 320 px. `AA_WIDE_FONT="'Courier New'"` repeats the checks with a much wider font, a stress test for fonts that differ from the development machine (CI runs on Linux).

## Files

- `harness/harness.js` – simulated `hass` object: `callWS`, `connection.subscribeMessage`, `user.is_admin`, `language`, failure and latency injection, connection loss.
- `harness/index.html` – empty stage page.
- `fixtures/*.json` – backend responses written by `tests/test_frontend_fixtures.py`. Not hand-written.
- `graph-html.mjs` – browser checks for the native Graphify page `graphify-out/graph.html` (canvas, statistics against graph.json, search, info panel, JavaScript errors, offline behaviour as information); needs access to the vis-network CDN, otherwise it exits with code 3 (skipped, not passed); `node tests/frontend/graph-html.mjs [--verbose] [--html=<path>]`.
- `run.mjs` – runner: regression checks (all check groups, no JavaScript errors), `--measure`, `--verbose`, `--cdp-timeout=<ms>`. Exit codes and diagnostics: `docs/TESTING.md`, "Browser harness diagnostics".
- `cdp.mjs` – Chrome DevTools Protocol session and Chromium lifecycle: time limit per command, rejection on lost connection or Chromium exit, unexpected dialogs, dynamic DevTools port, cleanup of process and temporary profile.
- `runner-selftest.mjs` – negative tests of the runner infrastructure: `node tests/frontend/runner-selftest.mjs`.
- `cold-start.mjs` – cold start regression checks. Serves the real `adaptive-areas-loader.js`, `aa-entity-picker.js` and `adaptive-areas-panel.js` over HTTP from a local server (ETag and Last-Modified, no Cache-Control, like Home Assistant's static path for the panel) and opens `harness/cold-start.html` in a new browser document per scenario. `--frontend=<dir>` runs the checks against another copy of the frontend folder, for example a saved pre-fix copy; `--verbose`, `--cdp-timeout=<ms>` and the exit codes are the same as for `run.mjs`.
- `harness/cold-start.html` – loads the loader like Home Assistant (`<script type="module">`, then `document.createElement`, property assignment and `appendChild` when the script's load event fires; no `customElements.whenDefined`), with the simulated `hass` from `harness.js`.
- `baseline-before-modernisation.json` – measurements of the Phase E panel before the modernisation.
- `measure-after-step2.json` – measurements after the shell change (step 2). Focus is lost on subscription updates; this is the defect step 3 removes.

## Limits

- Only the harness is simulated. The real Home Assistant frontend, its theme engine and its translation loader are not part of this test.
- `run.mjs` injects the panel file directly and does not load the loader; the loader and the loading order of Home Assistant are covered only by `cold-start.mjs`, which reproduces that order from the Home Assistant frontend source (`load_resource.ts`, `ha-panel-custom.ts`) instead of running the real Home Assistant frontend.
- The backend fixtures come from a test instance; they are not captured from a live system.
- Fixtures contain one area (`kitchen`). Larger installations are not covered yet.

## Measurement comparison (step 3)

    node tests/frontend/run.mjs --measure --label=<name> --panel=<path-to-panel.js>

Seven repetitions per variant; results are written to `measure-<label>.json` with median, min and max. Variants used for the step-3 comparison: the original Phase E panel (`git show HEAD:custom_components/adaptive_areas/frontend/adaptive-areas-panel.js`), the panel after step 2, and the current panel.

Findings: focus survives a subscription update in 7 of 7 runs for the current panel and in 0 of 7 runs for the two earlier variants. Replaced DOM nodes per update drop from 2 to 1. Render time is below 1 ms in every variant and the spreads overlap; no render-time improvement is claimed.

Earlier navigation timings for the original panel were invalid (the test waited for the old tab label and timed out). Fixed by trying both labels.
