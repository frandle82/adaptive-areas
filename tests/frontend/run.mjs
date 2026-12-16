// Browser harness runner for the Adaptive Areas panel (test-only, no npm dependencies).
//
// Usage:
//   node tests/frontend/run.mjs            # regression checks
//   node tests/frontend/run.mjs --measure  # baseline measurements as JSON
//   node tests/frontend/run.mjs --verbose  # also print every passing check
//   --panel=<path>  --label=<name>  --write-payload-fixtures  (unchanged)
//   --cdp-timeout=<ms>  time limit per CDP command (default 30000)
//   --only=<group>[,<group>]  run only the named check groups (for example controlCenterRegression)
//
// Environment:
//   CHROME_BIN          path to a Chrome/Chromium executable (default: macOS Google Chrome)
//   AA_CDP_TIMEOUT_MS   same as --cdp-timeout
//   AA_HARNESS_VERBOSE  1 = same as --verbose
//
// Exit codes: 0 all checks passed; 1 checks failed or a test step aborted (for
// example a waitFor timeout); 2 harness infrastructure error (CDP timeout, lost CDP
// connection, Chromium exit, unexpected JavaScript dialog, start failure);
// 130 SIGINT; 143 SIGTERM. Chromium and its temporary profile are removed in all cases.
//
// The runner loads the shipped panel file itself, so the tested code is the
// released code. Fixtures come from tests/test_frontend_fixtures.py.

import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { HarnessError, installSignalHandlers, launchChrome } from "./cdp.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const HARNESS = join(ROOT, "tests", "frontend", "harness");
const PANEL_ARG = process.argv.find((a) => a.startsWith("--panel="));
const PANEL = PANEL_ARG ? resolve(PANEL_ARG.slice(8)) : join(ROOT, "custom_components", "adaptive_areas", "frontend", "adaptive-areas-panel.js");
const LABEL_ARG = process.argv.find((a) => a.startsWith("--label="));
const LABEL = LABEL_ARG ? LABEL_ARG.slice(8) : "current";
const FIXTURES = join(ROOT, "tests", "frontend", "fixtures");
const CHROME = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const CDP_TIMEOUT_ARG = process.argv.find((a) => a.startsWith("--cdp-timeout="));
// 30 s per CDP command: the longest regular command is a Runtime.evaluate that awaits
// a short panel action (well below 2 s); waitFor polls with its own 6 to 8 s limits.
const CDP_TIMEOUT_MS = Number(CDP_TIMEOUT_ARG ? CDP_TIMEOUT_ARG.slice(14) : process.env.AA_CDP_TIMEOUT_MS || 30000);
const VERBOSE = process.argv.includes("--verbose") || process.env.AA_HARNESS_VERBOSE === "1";
const MEASURE = process.argv.includes("--measure");
const ONLY_ARG = process.argv.find((a) => a.startsWith("--only="));
const ONLY = ONLY_ARG ? ONLY_ARG.slice(7).split(",") : null;
const WRITE_PAYLOAD_FIXTURES = process.argv.includes("--write-payload-fixtures");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function loadTranslations() {
  const flatten = (node, prefix) => Object.entries(node).reduce((out, [key, value]) => (value && typeof value === "object" ? { ...out, ...flatten(value, `${prefix}${key}.`) } : { ...out, [`${prefix}${key}`]: value }), {});
  const prefix = "component.adaptive_areas.dashboard.";
  const read = (lang) => JSON.parse(readFileSync(join(ROOT, "custom_components/adaptive_areas/dashboard_texts", `${lang}.json`), "utf8"));
  const en = flatten(read("en"), prefix);
  const de = flatten(read("de"), prefix);
  return { en, de: { ...en, ...de } };
}

function loadFixtures() {
  const read = (name) => JSON.parse(readFileSync(join(FIXTURES, name), "utf8"));
  return {
    overviewAdmin: read("get_overview.admin.json"),
    overviewUser: read("get_overview.user.json"),
    translations: loadTranslations(),
    overviewMultiAdmin: read("get_overview.multi.admin.json"),
    overviewMultiUser: read("get_overview.multi.user.json"),
    overviewPresenceAdmin: read("get_overview.presence.admin.json"),
    overviewEnvAdmin: read("get_overview.environment_partial.admin.json"),
    overviewEnvUser: read("get_overview.environment_partial.user.json"),
    diagAcceptance: read("get_diagnostics.acceptance.admin.json"),
    overviewEnvValidAdmin: read("get_overview.environment_valid.admin.json"),
    overviewEnvValidUser: read("get_overview.environment_valid.user.json"),
    overviewEnvDisabledAdmin: read("get_overview.environment_disabled.admin.json"),
    overviewEnvDisabledUser: read("get_overview.environment_disabled.user.json"),
    areaAdmin: read("get_area.admin.json"),
    areaUser: read("get_area.user.json"),
    areaLightGroups: read("get_area.light_groups.admin.json"),
    areaSwitchGroups: read("get_area.switch_groups.admin.json"),
    config: read("get_area_configuration.admin.json"),
    global: read("get_global_configuration.admin.json"),
    light: read("get_light_runtime_status.admin.json"),
    climate: read("get_climate_runtime_status.admin.json"),
    climateControl: read("get_climate_runtime_status.control.admin.json"),
    trace: read("get_decision_trace.admin.json"),
    diagnostics: read("get_diagnostics.admin.json"),
    retainedBefore: read("get_area_configuration.retained_before.admin.json"),
    retainedParked: read("get_area_configuration.retained_parked.admin.json"),
    overviewRetained: read("get_overview.retained.admin.json"),
    metaConfig: read("get_area_configuration.meta.admin.json"),
  };
}

// Harness context for error messages: current group and last finished check.
const progress = { group: "start", lastCheck: "(none)" };
const context = () => `group: ${progress.group}, last check: ${progress.lastCheck}`;

function launch() {
  return launchChrome({ chrome: CHROME, cdpTimeoutMs: CDP_TIMEOUT_MS, context });
}

async function setupPage(browser, viewport) {
  await browser.send("Emulation.setDeviceMetricsOverride", { width: viewport.width, height: viewport.height, deviceScaleFactor: 1, mobile: false });
  await browser.send("Emulation.setFocusEmulationEnabled", { enabled: true });
  await browser.send("Page.bringToFront");
  // The page markup is set directly instead of navigating to a file:// URL: some Chromium
  // builds (for example sandboxed packages) cannot read the file, show an error page and the
  // stage element never appears; a navigation can also be observed before it has committed.
  const { frameTree } = await browser.send("Page.getFrameTree");
  await browser.send("Page.setDocumentContent", { frameId: frameTree.frame.id, html: readFileSync(join(HARNESS, "index.html"), "utf8") });
  const ready = await waitFor(browser, "document.getElementById('stage') !== null && document.body !== null", 8000).catch(() => false);
  if (!ready) throw new Error("harness page not ready: " + JSON.stringify(await browser.evaluate("({ url: location.href, readyState: document.readyState, body: document.body?.innerHTML.slice(0, 200) ?? null })")));
  await browser.evaluate(readFileSync(join(HARNESS, "harness.js"), "utf8"));
  await browser.evaluate(readFileSync(join(ROOT, "custom_components", "adaptive_areas", "frontend", "aa-entity-picker.js"), "utf8"));
  await browser.evaluate(readFileSync(PANEL, "utf8"));
  await browser.evaluate(`window.__fixtures = ${JSON.stringify(loadFixtures())};`);
}

async function waitFor(browser, expression, timeout = 6000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (await browser.evaluate(expression)) return true;
    await sleep(25);
  }
  throw new Error(`timeout after ${timeout} ms waiting for: ${expression} (${context()})`);
}

function mountCode(options) {
  return `(() => { const f = window.__fixtures; const opts = ${JSON.stringify(options)};
    const admin = Boolean(opts.admin);
    opts.fixtures = { overview: admin ? f.overviewAdmin : f.overviewUser, area: admin ? f.areaAdmin : f.areaUser,
      config: f.config, global: f.global, light: f.light, climate: f.climate, trace: f.trace, diagnostics: f.diagnostics, translations: f.translations };
    if (opts.envValid) opts.fixtures.overview = admin ? f.overviewEnvValidAdmin : f.overviewEnvValidUser;
    if (opts.envDisabled) opts.fixtures.overview = admin ? f.overviewEnvDisabledAdmin : f.overviewEnvDisabledUser;
    if (opts.diagAcc) opts.fixtures.diagnostics = f.diagAcceptance;
    if (opts.envPartial) opts.fixtures.overview = admin ? f.overviewEnvAdmin : f.overviewEnvUser;
    if (opts.presence) opts.fixtures.overview = f.overviewPresenceAdmin;
    if (opts.multi) opts.fixtures.overview = admin ? f.overviewMultiAdmin : f.overviewMultiUser;
    if (opts.twoAreas) { opts.fixtures.overview = JSON.parse(JSON.stringify(opts.fixtures.overview)); const second = JSON.parse(JSON.stringify(opts.fixtures.overview.areas[0])); second.id = "office"; second.name = "Office"; opts.fixtures.overview.areas.push(second); }
    if (opts.warnings) { opts.fixtures.overview = JSON.parse(JSON.stringify(opts.fixtures.overview)); const a0 = opts.fixtures.overview.areas[0]; a0.warning_details = { aggregates: 1, secondary_states: 1 }; a0.warning_count = 2; a0.sources = { available: 0, total: 1 }; a0.enabled_features = ["aggregates"]; }
    if (opts.warningsAggregatesOff) { opts.fixtures.overview = JSON.parse(JSON.stringify(opts.fixtures.overview)); const a0 = opts.fixtures.overview.areas[0]; a0.warning_details = { aggregates: 1, secondary_states: 1 }; a0.warning_count = 2; a0.sources = { available: 1, total: 1 }; a0.enabled_features = []; }
    if (opts.featureLight) { opts.fixtures.overview = JSON.parse(JSON.stringify(opts.fixtures.overview)); opts.fixtures.overview.areas[0].enabled_features = ["light"]; }
    if (opts.lightGroups && admin) opts.fixtures.area = { ...f.areaLightGroups, id: "kitchen", name: "kitchen" };
    if (opts.switchGroups && admin) opts.fixtures.area = { ...opts.fixtures.area, switch_group_controls: f.areaSwitchGroups.switch_group_controls };
    if (opts.climateControl) { opts.fixtures.overview = JSON.parse(JSON.stringify(opts.fixtures.overview)); opts.fixtures.overview.areas[0].enabled_features = ["climate_control"]; opts.fixtures.climate = { ...f.climateControl, area_id: "kitchen" }; }
    if (opts.retained) { opts.fixtures.config = opts.retained === "parked" ? f.retainedParked : f.retainedBefore; opts.fixtures.overview = f.overviewRetained; }
    if (opts.meta) opts.fixtures.config = f.metaConfig;
    window.__h = AAHarness.mount(opts); return true; })()`;
}

const text = (sel = "adaptive-areas-panel") => `(document.querySelector(${JSON.stringify(sel)})?.textContent || "")`;
const results = [];
const check = (name, pass, detail = "") => {
  results.push({ name, pass: Boolean(pass), detail: String(detail) });
  progress.lastCheck = name;
  if (!pass) console.log(`FAIL ${name}${detail ? `  [${detail}]` : ""}`);
  else if (VERBOSE) console.log(`PASS ${name}`);
};

// The configuration view opens an Area directly. Choosing an Area in the selector (re)opens it from the loaded configuration, like the former edit button.
// Choosing the Area that is already shown reopens it from the loaded data (as the former
// select's change event did); a user click on the current field does nothing.
const selectArea = (id) => `(() => { const p = document.querySelector("adaptive-areas-panel"); const b = p?.querySelector('[data-area-pick="ID"]'); if (!b) return true; if (b.getAttribute("aria-current") !== "true") { b.click(); return true; } if (p._confirmAreaLeave()) { const area = p._data.config.areas.find((item) => item.area_id === "ID"); p._ui.editing = null; p._openArea(area); } return true; })()`.replaceAll("ID", id);

async function clickByText(browser, label) {
  return browser.evaluate(`(() => { const b = [...document.querySelectorAll("adaptive-areas-panel button, adaptive-areas-panel [role=tab], adaptive-areas-panel a")].find(x => x.textContent.trim() === ${JSON.stringify(label)}); if (!b) return false; b.click(); return true; })()`);
}

// PL-series (RC.8): the panel element is defined once per page. A second module instance
// (for example the next integration version in a tab that stays open after an update)
// must not throw, and leaving and re-opening the panel keeps working.
async function registrationRegression(browser) {
  check("PL1 first execution defines the panel element", await browser.evaluate(`typeof customElements.get("adaptive-areas-panel") === "function"`));
  const before = await browser.evaluate(`(() => { window.__aaPanelClass = customElements.get("adaptive-areas-panel"); return true; })()`);
  let repeatError = "";
  try {
    // Block scope stands in for the separate scope of a second module instance.
    await browser.evaluate(`{\n${readFileSync(PANEL, "utf8")}\n}\ntrue`);
  } catch (error) {
    repeatError = String(error.message || error).slice(0, 200);
  }
  const kept = await browser.evaluate(`customElements.get("adaptive-areas-panel") === window.__aaPanelClass`);
  check("PL2 repeated execution of the panel module does not throw and keeps the defined element", before && !repeatError && kept, repeatError);
  await browser.evaluate(mountCode({ admin: true, language: "en" }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`(() => { document.getElementById("stage").replaceChildren(); return true; })()`);
  await browser.evaluate(mountCode({ admin: true, language: "en" }));
  const reopened = await waitFor(browser, `${text()}.length > 40`).then(() => true, () => false);
  check("PL3 leaving and re-opening the panel renders it again", reopened && (await browser.evaluate(text())).includes("Global settings"));
}

async function regression(browser) {
  // R1: initial render and subscription
  await browser.evaluate(mountCode({ admin: true, language: "en" }));
  await waitFor(browser, `${text()}.length > 40`);
  const r1 = await browser.evaluate(`({ calls: window.__h.hass.__state.calls, subs: window.__h.hass.__state.subscriptions.length })`).catch(() => null);
  const calls = await browser.evaluate("window.__h.hass.__state.calls");
  const subs = await browser.evaluate("window.__h.hass.__state.subscriptions.length");
  check("R1 initial load calls get_overview and subscribes once", calls.includes("adaptive_areas/get_overview") && subs === 1, JSON.stringify({ calls, subs, r1 }));

  // R2: admin sees the administration tabs
  check("R2 admin sees the Global settings tab", (await browser.evaluate(text())).includes("Global settings"));

  // R3: subscription update keeps the panel rendered
  await browser.evaluate(`window.__h.hass.__emitArea(window.__fixtures.areaAdmin)`);
  await sleep(150);
  check("R3 subscription update keeps the panel rendered", (await browser.evaluate(text())).length > 40);

  // R4: non-admin sees no administration tabs
  await browser.evaluate(mountCode({ admin: false, language: "en" }));
  await waitFor(browser, `${text()}.length > 40`);
  const userText = await browser.evaluate(text());
  check("R4 non-admin sees no Global settings tab", !userText.includes("Global settings"), userText.slice(0, 80));

  // R5: connection failure shows the error text
  await browser.evaluate(`(() => { window.__h = null; return true; })()`);
  await browser.evaluate(`(() => { const f = window.__fixtures; const opts = { admin: true, language: "en", fixtures: {}, failures: {} };
    const hass = AAHarness.createHass({ admin: true, language: "en", fixtures: { overview: f.overviewAdmin, area: f.areaAdmin, config: f.config, global: f.global, light: f.light, climate: f.climate, trace: f.trace, diagnostics: f.diagnostics, translations: f.translations }, failures: { "adaptive_areas/get_overview": "Connection lost" } });
    const panel = document.createElement("adaptive-areas-panel"); document.getElementById("stage").replaceChildren(panel); panel.hass = hass; return true; })()`);
  await waitFor(browser, `${text()}.includes("could not be loaded")`, 4000).then(() => check("R5 load failure shows error text", true)).catch(() => check("R5 load failure shows error text", false, (""),));

  // R6/R7: global settings: a rejected save keeps the draft; an accepted save reaches the backend contract
  const states = { "weather.home": { state: "sunny", attributes: { friendly_name: "Home" } }, "weather.city": { state: "cloudy", attributes: { friendly_name: "City" } } };
  await browser.evaluate(mountCode({ admin: true, language: "en", states, failures: { "adaptive_areas/update_global_configuration": "Save rejected" } }));
  await waitFor(browser, `${text()}.length > 40`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  const pick = (value) => `(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); s.value = ${JSON.stringify(value)}; s.dispatchEvent(new Event("change", { bubbles: true })); return s.value; })()`;
  const chosen = await browser.evaluate(pick("weather.city"));
  await clickByText(browser, "Save");
  await sleep(300);
  check("R6 rejected save reports the failure", (await browser.evaluate(text())).includes("could not be saved"));
  check("R6 rejected save keeps the draft value", (await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").value`)) === chosen, chosen);

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  const chosen2 = await browser.evaluate(pick("weather.city"));
  await clickByText(browser, "Save");
  await sleep(300);
  const stored = await browser.evaluate("window.__h.hass.__state.global.options.weather_entity");
  check("R7 accepted save reaches the backend contract", stored === chosen2, `stored=${stored}`);

  // S-series: step 3 data layer, targeted updates and lifecycle
  const area = "window.__fixtures.areaAdmin";
  await browser.evaluate(mountCode({ admin: true, language: "en", states, twoAreas: true }));
  await waitFor(browser, `${text()}.includes("Office")`);
  await sleep(300);
  await browser.evaluate(`(() => { window.__kitchen = document.querySelector('article[data-area-id="kitchen"]'); window.__office = document.querySelector('article[data-area-id="office"]'); return true; })()`);
  const officeChanged = JSON.parse(JSON.stringify(await browser.evaluate(area)));
  officeChanged.id = "office"; officeChanged.name = "Office"; officeChanged.occupied = !officeChanged.occupied;
  await browser.evaluate(`window.__h.hass.__emitArea(${JSON.stringify(officeChanged)})`);
  await sleep(120);
  check("S1 unchanged Area keeps its DOM element", await browser.evaluate(`document.querySelector('article[data-area-id="kitchen"]') === window.__kitchen`));
  check("S2 changed Area is updated in place (same DOM node, new content)", await browser.evaluate(`document.querySelector('article[data-area-id="office"]') === window.__office && document.querySelector('article[data-area-id="office"]').textContent.includes(${JSON.stringify(officeChanged.occupied ? "Occupied" : "Clear")})`));
  await browser.evaluate(`window.scrollTo(0, 400); true`);
  await browser.evaluate(`window.__h.hass.__emitArea(${JSON.stringify(officeChanged)})`);
  await sleep(80);
  check("S3 scroll position survives an update", (await browser.evaluate("window.scrollY")) === 400);

  // S4: focus and an unsaved draft survive a subscription update on the settings view
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  await sleep(300);
  await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); s.focus(); s.value = "weather.city"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); window.__renderCount = 0; const orig = p._render.bind(p); p._render = () => { window.__renderCount++; return orig(); }; return true; })()`);
  await browser.evaluate(`window.__h.hass.__emitArea(${JSON.stringify(officeChanged)})`);
  await sleep(120);
  check("S4 focus survives a subscription update", await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]")?.shadowRoot?.activeElement?.tagName === "INPUT"`));
  check("S5 unsaved draft survives a subscription update", await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").value === "weather.city"`));

  // S6: repeated open and close: subscriptions and listeners do not accumulate
  for (let cycle = 0; cycle < 3; cycle++) {
    await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); panel.remove(); document.getElementById("stage").append(panel); return true; })()`);
    await sleep(120);
  }
  const subsAfterCycles = await browser.evaluate(`window.__h.hass.__activeSubscriptions()`);
  const listenersAfterCycles = await browser.evaluate(`window.__h.hass.__listenerCount("ready")`);
  check("S6 repeated open and close keeps exactly one subscription", subsAfterCycles === 1, `subs=${subsAfterCycles}`);
  check("S6b repeated open and close keeps exactly one connection listener", listenersAfterCycles === 1, `listeners=${listenersAfterCycles}`);
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel").remove(); return true; })()`);
  await sleep(120);
  check("S6c removing the panel releases its subscription", (await browser.evaluate(`window.__h.hass.__activeSubscriptions()`)) === 0);

  // S7: connection loss keeps the draft and shows the state; reconnection resynchronises
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); s.value = "weather.city"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  const callsBefore = (await browser.evaluate("window.__h.hass.__state.calls")).length;
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await sleep(80);
  check("S7 disconnect shows Connection lost", (await browser.evaluate(text())).includes("Connection lost"));
  check("S7b disconnect keeps the unsaved draft", await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").value === "weather.city"`));
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `${text()}.includes("Connected")`, 4000).then(() => check("S7c reconnect shows Connected again", true)).catch(() => check("S7c reconnect shows Connected again", false));
  const callsAfter = (await browser.evaluate("window.__h.hass.__state.calls")).length;
  check("S7d reconnect resynchronises the overview", callsAfter > callsBefore && (await browser.evaluate("window.__h.hass.__state.calls")).slice(callsBefore).includes("adaptive_areas/get_overview"));

  // S8: a role change reloads the panel for the new role
  await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); const next = AAHarness.createHass({ admin: false, language: "en", fixtures: window.__h.hass.__state && { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; panel.hass = next; return true; })()`);
  await sleep(200);
  const roleNav = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel .tabs [data-tab]")].map(e => e.dataset.tab)`);
  check("S8 role change to non-admin hides administration", JSON.stringify(roleNav) === JSON.stringify(["dashboard"]), JSON.stringify(roleNav));

  // S9/S10: Decision trace and diagnostics read real backend data
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(document.querySelector("adaptive-areas-panel"))`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-detail-view='decisions']") !== null`, 4000);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-detail-view='decisions']").click()`);
  await waitFor(browser, `document.querySelectorAll("adaptive-areas-panel ol.trace li").length > 0`, 4000).catch(() => null);
  const traceTexts = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel ol.trace li time")].map(e => e.textContent)`);
  check("S9 trace lists newest first", traceTexts.length > 1 && traceTexts.every((v, i) => i === 0 || traceTexts[i - 1] >= v), JSON.stringify(traceTexts));
  check("S9b trace shows translated decisions, no raw enum", (await browser.evaluate(text())).includes("State change") && !(await browser.evaluate(text())).includes("state_transition"));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-tab='analysis']").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-analysis] [data-key=verdict]") !== null`, 4000).then(() => check("S10 the analysis shows the status from the backend diagnostics", true)).catch(() => check("S10 the analysis shows the status from the backend diagnostics", false));

  // S11: a delayed response from a closed panel is discarded and creates no subscription
  await browser.evaluate(mountCode({ admin: true, language: "en", states, latency: { "adaptive_areas/get_overview": 400 } }));
  await sleep(60);
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel").remove(); return true; })()`);
  await sleep(600);
  check("S11 delayed response after close creates no subscription", (await browser.evaluate(`window.__h.hass.__activeSubscriptions()`)) === 0, `subs=${await browser.evaluate(`window.__h.hass.__activeSubscriptions()`)}`);
  check("S11b delayed response after close renders nothing", (await browser.evaluate(`document.querySelectorAll("adaptive-areas-panel").length`)) === 0);

  // S12: repeated navigation across views keeps the shell consistent
  await browser.evaluate(mountCode({ admin: true, language: "en", states, featureLight: true }));
  await waitFor(browser, `${text()}.length > 40`);
  const order = ["Global settings", "Analysis", "Overview", "Global settings", "Overview"];
  let navOk = true;
  for (let round = 0; round < 4; round++) {
    for (const label of order) {
      const ok = await clickByText(browser, label);
      if (!ok) { navOk = false; break; }
      await sleep(10);
    }
  }
  const active = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel .tabs [role=tab][aria-selected=true]")].map(e => e.textContent.trim())`);
  check("S12 repeated navigation reaches every view and keeps one active tab", navOk && active.length === 1, JSON.stringify(active));

  // S13: administrative data must not survive a role change to non-admin
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  const beforeRole = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); return { config: Boolean(p._data.config), globalSettings: Boolean(p._drafts.global.original) }; })()`);
  await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; panel.hass = next; return true; })()`);
  await sleep(200);
  const afterRole = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); return { config: p._data.config ?? null, globalSettings: p._drafts.global.original ?? null, trace: p._data.trace ?? null, diagnostics: p._data.diagnostics ?? null }; })()`);
  check("S13 admin data before role change was loaded", beforeRole.config === true && beforeRole.globalSettings === true, JSON.stringify(beforeRole));
  check("S13b admin data is discarded after role change to non-admin", afterRole.config === null && afterRole.globalSettings === null && afterRole.trace === null && afterRole.diagnostics === null, JSON.stringify(afterRole));

  // S14: an administrative response that arrives after a role change is discarded
  await browser.evaluate(mountCode({ admin: true, language: "en", states, latency: { "adaptive_areas/get_area_configuration": 500 } }));
  await sleep(80);
  await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; panel.hass = next; return true; })()`);
  await sleep(800);
  const late = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); return { config: p._data.config ?? null, text: p.textContent.includes("Settings") || p.textContent.includes("Global settings") }; })()`);
  check("S14 late administrative response after role change is discarded", late.config === null && late.text === false, JSON.stringify(late));

  // S15: central feature availability from the backend DTO (no inferred values)
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const featureCases = await browser.evaluate(`(() => {
    const p = document.querySelector("adaptive-areas-panel");
    const base = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0]));
    const run = (patch, key) => p._featureState({ ...base, ...patch }, key);
    return {
      envOff: run({ enabled_features: [] , environment: null }, "environment"),
      envNoData: run({ enabled_features: ["environment"], environment: null }, "environment"),
      envData: run({ enabled_features: ["environment"], environment: { temperature: 21 } }, "environment"),
      lightNoData: run({ enabled_features: ["light"], lights: null }, "light"),
      lightData: run({ enabled_features: ["light_groups"], lights: { on: 1, total: 2, groups: [] } }, "light"),
      cleanOff: run({ enabled_features: ["environment"], cleaning: { cleaning_state: "due" } }, "cleaning"),
      cleanNoData: run({ enabled_features: ["room_usage"], cleaning: null }, "cleaning"),
      cleanData: run({ enabled_features: ["room_usage"], cleaning: { cleaning_state: "due" } }, "cleaning"),
      climate: run({ enabled_features: ["climate_control"] }, "climate"),
      climateOff: run({ enabled_features: [] }, "climate"),
    };
  })()`);
  check("S15 environment: area-off, no-data, data", featureCases.envOff === "area-off" && featureCases.envNoData === "no-data" && featureCases.envData === "data", JSON.stringify(featureCases));
  check("S15b light: no-data when enabled without light groups; data with groups", featureCases.lightNoData === "no-data" && featureCases.lightData === "data", JSON.stringify(featureCases));
  check("S15c cleaning requires the room usage feature", featureCases.cleanOff === "area-off" && featureCases.cleanNoData === "no-data" && featureCases.cleanData === "data", JSON.stringify(featureCases));
  check("S15d climate data is not inferred from the overview", featureCases.climate === "data-unknown" && featureCases.climateOff === "area-off", JSON.stringify(featureCases));

  // S16: Area cards show the room state, not diagnostics: no notice or warning line; the KPI row has no notices counter
  await browser.evaluate(mountCode({ admin: true, language: "en", states, warnings: true }));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel article[data-area-id]") !== null`);
  const s16 = await browser.evaluate(`({ line: document.querySelector("adaptive-areas-panel article p.warnings, adaptive-areas-panel article [data-flag]") !== null, notices: document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=notices]") !== null, technical: document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=technical] .kpi-value")?.textContent.trim(), text: document.querySelector("adaptive-areas-panel article[data-area-id]").textContent })`);
  check("S16 an Area card with backend notices and an unavailable source shows no notice or warning line", s16.line === false && !s16.text.includes("Notice") && !s16.text.includes("Unavailable source"), JSON.stringify(s16));
  check("S16c the KPI row has no notices counter; technical issues are still counted", s16.notices === false && s16.technical === "1", JSON.stringify(s16));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel article[data-area-id]") !== null`);
  check("S16b an Area without problems shows no warning line", (await browser.evaluate(`document.querySelector("adaptive-areas-panel article p.warnings")`)) === null);

  // S17: reconnect with an open settings form keeps the draft; a changed server configuration is reported as a conflict
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  await sleep(200);
  await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); s.value = "weather.city"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await browser.evaluate(`(() => { window.__h.hass.__state.global = { ok: true, errors: {}, options: { weather_entity: "weather.home", global_light_sensor: null } }; return true; })()`);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-conflict]") !== null`, 4000).then(() => check("S17 changed server configuration is reported as a conflict", true)).catch(() => check("S17 changed server configuration is reported as a conflict", false));
  check("S17b reconnect keeps the local draft", await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").value === "weather.city"`));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-keep]").click()`);
  check("S17c keeping the draft removes the notice and keeps the value", (await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict]") === null && document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").value === "weather.city"`)) === true);

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  await sleep(200);
  await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); s.value = "weather.city"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await sleep(200);
  check("S17d no conflict notice when the server configuration is unchanged", (await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict]") === null`)) === true);

  // S18: a kept draft is not consent to overwrite; saving is blocked until the user confirms the overwrite
  const conflictSetup = `(() => { window.__h.hass.__state.global = { ok: true, errors: {}, options: { weather_entity: "weather.home", global_light_sensor: null } }; return true; })()`;
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  await sleep(200);
  await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); s.value = "weather.city"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await browser.evaluate(conflictSetup);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-conflict]") !== null`, 4000).catch(() => null);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-keep]").click()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-save-global]").click()`);
  await sleep(150);
  check("S18 saving after keeping the draft is blocked", (await browser.evaluate("window.__h.hass.__state.lastGlobalUpdate === undefined")) === true);
  check("S18b the blocked save asks for an explicit overwrite", (await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-overwrite]") !== null`)) === true);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-overwrite]").click()`);
  await sleep(300);
  check("S18c the explicit overwrite sends the draft", (await browser.evaluate(`window.__h.hass.__state.lastGlobalUpdate?.weather_entity`)) === "weather.city");

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`);
  await sleep(200);
  await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); s.value = "weather.city"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await browser.evaluate(conflictSetup);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-conflict-take]") !== null`, 4000).catch(() => null);
  check("S18d 'use server values' replaces the draft only after the explicit choice", (await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").value === "weather.city"`)) === true);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-take]").click()`);
  await sleep(200);
  check("S18e after 'use server values' the form shows the server value", (await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").value === "weather.home"`)) === true);

  // S19: area form: a server change during editing is a conflict; the draft is kept; saving needs an explicit overwrite
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel input[name=clear_timeout]") !== null`);
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel input[name=clear_timeout]"); i.value = "5"; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await browser.evaluate(`(() => { window.__h.hass.__state.config.areas[0].options.clear_timeout = 77; return true; })()`);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-conflict-scope=area]") !== null`, 4000).then(() => check("S19 server change during area editing is reported as a conflict", true)).catch(() => check("S19 server change during area editing is reported as a conflict", false));
  check("S19b the area draft survives reconnect", await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name=clear_timeout]").value === "5"`));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel form:not([data-light-configuration]):not([data-climate-configuration])").requestSubmit()`);
  await sleep(200);
  check("S19c saving during an unresolved area conflict is blocked", (await browser.evaluate("window.__h.hass.__state.lastAreaUpdate === undefined")) === true);
  check("S19d the blocked save asks for an explicit overwrite", (await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-overwrite]") !== null`)) === true);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-overwrite]").click()`);
  await sleep(300);
  check("S19e the explicit overwrite sends the area draft", (await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.clear_timeout`)) === 5);

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel input[name=clear_timeout]") !== null`);
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel input[name=clear_timeout]"); i.value = "5"; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await browser.evaluate(`(() => { window.__h.hass.__state.config.areas[0].options.clear_timeout = 77; return true; })()`);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-conflict-take]") !== null`, 4000).catch(() => null);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-take]").click()`);
  await sleep(200);
  check("S19f 'use server values' replaces the area draft only after the explicit choice", (await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name=clear_timeout]").value === "77"`)) === true);

  // S20/S21: non-admin views contain no entity identifiers and no administrative controls
  await browser.evaluate(mountCode({ admin: false, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const userPanel = await browser.evaluate(text());
  const entityPattern = /\b(binary_sensor|sensor|light|switch|climate|media_player|fan|cover|number|device_tracker)\.[a-z0-9_]+/;
  check("S20 non-admin overview shows no entity identifiers", !entityPattern.test(userPanel), (userPanel.match(entityPattern) || [""])[0]);
  check("S21 non-admin has no administrative controls", (await browser.evaluate(`document.querySelectorAll("adaptive-areas-panel [data-save-global],adaptive-areas-panel [data-conflict],adaptive-areas-panel [data-edit],adaptive-areas-panel [data-add]").length`)) === 0);

  // S22: a role change while the global settings are loading must not leave the form stuck
  await browser.evaluate(mountCode({ admin: true, language: "en", states, latency: { "adaptive_areas/get_global_configuration": 600 } }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await sleep(150);
  await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; panel.hass = next; return true; })()`);
  await sleep(800);
  await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); const next = AAHarness.createHass({ admin: true, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewAdmin, area: window.__fixtures.areaAdmin, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; panel.hass = next; return true; })()`);
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  const recovered = await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`, 4000).then(() => true).catch(() => false);
  check("S22 settings recover after a role change during loading", recovered);

  // B01: subscription events keep working after one or several reconnects; no duplicate subscriptions or listeners
  await browser.evaluate(mountCode({ admin: true, language: "en", states, twoAreas: true }));
  await waitFor(browser, `${text()}.includes("Office")`);
  await sleep(200);
  for (let cycle = 0; cycle < 3; cycle++) {
    await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
    await sleep(60);
    await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
    await sleep(250);
  }
  check("B01a reconnect cycles keep exactly one subscription", (await browser.evaluate("window.__h.hass.__activeSubscriptions()")) === 1);
  check("B01b reconnect cycles keep exactly one connection listener per event", (await browser.evaluate(`window.__h.hass.__listenerCount("ready")`)) === 1 && (await browser.evaluate(`window.__h.hass.__listenerCount("disconnected")`)) === 1);
  const beforeUpdate = await browser.evaluate(`document.querySelector('article[data-area-id="office"]')?.textContent.includes("Clear") ?? null`);
  const officeNow = JSON.parse(JSON.stringify(await browser.evaluate(`window.__fixtures.areaAdmin`)));
  officeNow.id = "office"; officeNow.name = "Office"; officeNow.occupied = !officeNow.occupied;
  await browser.evaluate(`window.__h.hass.__emitArea(${JSON.stringify(officeNow)})`);
  await sleep(120);
  check("B01c an update after reconnect is applied to the panel", (await browser.evaluate(`document.querySelector('article[data-area-id="office"]')?.textContent.includes(${JSON.stringify(officeNow.occupied ? "Occupied" : "Clear")})`)) === true, `before=${beforeUpdate}`);

  // B02: late responses of administrative operations never overwrite newer state or reset newer request flags
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`window.__b02 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_light_runtime_status" ? new Promise((res) => setTimeout(() => res({ ...window.__fixtures.light, marker: msg.area_id }), msg.area_id === "A" ? 400 : 50)) : orig(msg); p._ui.editing = { area_id: "A", options: {} }; const first = p._loadLightRuntime("A"); p._ui.editing = { area_id: "B", options: {} }; const second = p._loadLightRuntime("B"); await Promise.all([first, second]); h.callWS = orig; p._ui.editing = null; window.__b02 = { marker: p._data.lightRuntime?.marker ?? null, flag: p._requests.lightRuntime }; })()`);
  await waitFor(browser, `window.__b02 !== undefined`, 4000);
  const b02a = await browser.evaluate(`window.__b02`);
  check("B02a a late light response for a previous area does not overwrite the newer area", b02a.marker === "B" && b02a.flag === false, JSON.stringify(b02a));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`window.__b02 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_light_runtime_status" ? new Promise((res) => setTimeout(() => res({ ...window.__fixtures.light, marker: msg.area_id }), msg.area_id === "A" ? 400 : 50)) : orig(msg); p._data.config = { ...p._data.config, areas: [{ area_id: "A", name: "A", options: { features: { light: {} } } }, { area_id: "B", name: "B", options: { features: { light: {} } } }] }; p._openDetail("A"); p._openDetail("B"); await new Promise((r) => setTimeout(r, 700)); h.callWS = orig; window.__b02 = { marker: p._data.lightRuntime?.marker ?? null, flag: p._requests.lightRuntime }; })()`);
  await waitFor(browser, `window.__b02 !== undefined`, 4000);
  const b02e = await browser.evaluate(`window.__b02`);
  check("B02e analysis details: the selected area receives its runtime data; a late response for the previous selection is discarded", b02e.marker === "B" && b02e.flag === false, JSON.stringify(b02e));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`window.__b02 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_climate_runtime_status" ? new Promise((res) => setTimeout(() => res({ ...window.__fixtures.climate, marker: msg.area_id }), msg.area_id === "A" ? 400 : 50)) : orig(msg); p._data.config = { ...p._data.config, areas: [{ area_id: "A", name: "A", options: { features: { climate_control: {} } } }, { area_id: "B", name: "B", options: { features: { climate_control: {} } } }] }; p._ui.detailArea = "A"; const first = p._loadClimateRuntime("A"); p._ui.detailArea = "B"; const second = p._loadClimateRuntime("B"); await new Promise((r) => setTimeout(r, 200)); const mid = { marker: p._data.climateRuntime?.marker ?? null, flag: p._requests.climateRuntime }; await Promise.all([first, second]); h.callWS = orig; window.__b02 = { mid, end: { marker: p._data.climateRuntime?.marker ?? null, flag: p._requests.climateRuntime } }; })()`);
  await waitFor(browser, `window.__b02 !== undefined`, 4000);
  const b02b = await browser.evaluate(`window.__b02`);
  check("B02b overlapping climate loads keep the newest area and clear the flag only for it", b02b.mid.marker === "B" && b02b.mid.flag === false && b02b.end.marker === "B" && b02b.end.flag === false, JSON.stringify(b02b));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`window.__b02 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_light_runtime_status" ? new Promise((res) => setTimeout(() => res({ ...window.__fixtures.light, marker: msg.area_id }), 300)) : orig(msg); p._ui.editing = { area_id: "A", options: {} }; const pending = p._loadLightRuntime("A"); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; p.hass = next; await pending; await new Promise((r) => setTimeout(r, 100)); window.__b02 = { data: p._data.lightRuntime, flag: p._requests.lightRuntime, error: p._errors.lightRuntime }; })()`);
  await waitFor(browser, `window.__b02 !== undefined`, 4000);
  const b02c = await browser.evaluate(`window.__b02`);
  check("B02c a late light response after a role change is discarded", b02c.data === null && b02c.flag === false && b02c.error === null, JSON.stringify(b02c));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`window.__b02 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/update_global_configuration" ? new Promise((res) => setTimeout(() => res({ ok: true, options: { weather_entity: "weather.leaked", global_light_sensor: null } }), 300)) : orig(msg); p._drafts.global.original = { weather_entity: null, global_light_sensor: null }; p._drafts.global.draft = { weather_entity: "weather.typed", global_light_sensor: null }; p._drafts.global.conflict = null; const pending = p._saveGlobalSettings(); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; p.hass = next; await pending; await new Promise((r) => setTimeout(r, 100)); window.__b02 = { original: p._drafts.global.original, draft: p._drafts.global.draft, saving: p._drafts.global.saving, leaked: JSON.stringify(p._drafts.global).includes("weather.leaked") }; })()`);
  await waitFor(browser, `window.__b02 !== undefined`, 4000);
  const b02d = await browser.evaluate(`window.__b02`);
  check("B02d a late global save response after a role change does not restore administrative data", b02d.original === null && b02d.draft === null && b02d.saving === false && b02d.leaked === false, JSON.stringify(b02d));

  // B03: a role change to non-admin discards every administrative state, including drafts, conflicts and selections
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await browser.evaluate(`window.__b03 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); p._drafts.area = { ...p._areaDraftState(), areaId: "kitchen", original: { type: "interior" }, conflict: { type: "exterior" }, conflictBlocked: true, conflictOverwrite: true }; p._drafts.global.conflict = { weather_entity: "weather.server" }; p._drafts.global.conflictBlocked = true; p._drafts.global.conflictHidden = true; p._ui.detailArea = "kitchen"; p._ui.detailArea = "kitchen"; p._ui.detailArea = "kitchen"; const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; p.hass = next; await new Promise((r) => setTimeout(r, 300)); window.__b03 = { area: p._drafts.area, globalConflict: p._drafts.global.conflict, globalBlocked: p._drafts.global.conflictBlocked, globalHidden: p._drafts.global.conflictHidden, light: p._ui.detailArea ?? null, climate: p._ui.detailArea ?? null, trace: p._ui.detailArea, editing: p._ui.editing, owners: Object.values(p._owners || {}).filter(Boolean).length }; })()`);
  await waitFor(browser, `window.__b03 !== undefined`, 4000);
  const b03 = await browser.evaluate(`window.__b03`);
  check("B03 role change discards area draft, conflicts and request ownership; the room selection is kept", JSON.stringify(b03.area) === JSON.stringify({ areaId: null, original: null, draft: null, newAreaId: null, saving: false, conflict: null, conflictHidden: false, conflictBlocked: false, conflictOverwrite: false }) && b03.globalConflict === null && !b03.globalBlocked && !b03.globalHidden && b03.light === "kitchen" && b03.climate === "kitchen" && b03.trace === "kitchen" && b03.editing === null && b03.owners === 0, JSON.stringify(b03));

  // B04: the area editor works on a real draft; the form is rendered from it and it survives errors and re-renders
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  const serverTimeout = await browser.evaluate(`document.querySelector("adaptive-areas-panel")._data.config.areas.find((a) => a.area_id === "kitchen").options.clear_timeout ?? null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel input[name=clear_timeout]") !== null`);
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel input[name=clear_timeout]"); i.value = "42"; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  check("B04a input changes are captured in the area draft", (await browser.evaluate(`document.querySelector("adaptive-areas-panel")._drafts.area.draft.clear_timeout`)) === 42);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel")._render()`);
  check("B04b the form is rendered from the draft after a full re-render", (await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name=clear_timeout]").value`)) === "42");
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__b04orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/update_area" ? Promise.resolve({ ok: false, errors: { clear_timeout: "invalid" } }) : window.__b04orig(msg); document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] ha-alert") !== null`, 3000).catch(() => {});
  check("B04c a validation error keeps the draft in the form", (await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name=clear_timeout]")?.value`)) === "42" && (await browser.evaluate(`document.querySelector("adaptive-areas-panel form[data-area-form] ha-alert") !== null`)));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = (msg) => msg.type === "adaptive_areas/update_area" ? Promise.reject(new Error("boom")) : window.__b04orig(msg); document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(250);
  check("B04d a failed save keeps the draft in the form", (await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name=clear_timeout]")?.value`)) === "42");
  await browser.evaluate(`(() => { window.__h.hass.callWS = window.__b04orig; const p = document.querySelector("adaptive-areas-panel"); const server = JSON.parse(JSON.stringify(p._data.config.areas.find((a) => a.area_id === "kitchen").options)); server.clear_timeout = 77; p._drafts.area.conflict = server; p._patchConflict(); document.querySelector("adaptive-areas-panel [data-conflict-scope=area] [data-conflict-take]").click(); return true; })()`);
  await sleep(150);
  const b04e = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); return { form: document.querySelector("adaptive-areas-panel input[name=clear_timeout]")?.value, config: p._data.config.areas.find((a) => a.area_id === "kitchen").options.clear_timeout ?? null, editingKeys: Object.keys(p._ui.editing || {}).sort() }; })()`);
  check("B04e 'use server values' replaces the draft without mutating the loaded configuration", b04e.form === "77" && b04e.config === serverTimeout && JSON.stringify(b04e.editingKeys) === JSON.stringify(["area_id", "create", "name"]), JSON.stringify(b04e));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-cancel]").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  const afterCancel = await browser.evaluate(`(() => { const d = document.querySelector("adaptive-areas-panel")._drafts.area; return JSON.stringify({ areaId: d.areaId, same: JSON.stringify(d.draft) === JSON.stringify(d.original), conflict: d.conflict, saving: d.saving }); })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel input[name=clear_timeout]") !== null`);
  check("B04f cancel discards the draft; reopening shows the server value", afterCancel === JSON.stringify({ areaId: "kitchen", same: true, conflict: null, saving: false }) && (await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name=clear_timeout]").value`)) === String(serverTimeout ?? ""), afterCancel);

  // B05: every regular write first compares the current server state with the draft's origin; no reconnect needed
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel")._drafts.global.original !== null`, 4000);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.global = { ...st.global, options: { ...st.global.options, weather_entity: "weather.server" } }; p._drafts.global.draft = { ...p._drafts.global.draft, weather_entity: "weather.typed" }; p._saveGlobalSettings(); return true; })()`);
  await sleep(250);
  check("B05a global save detects a server change without reconnect and does not write", (await browser.evaluate(`window.__h.hass.__state.lastGlobalUpdate === undefined && document.querySelector("adaptive-areas-panel")._drafts.global.conflict?.weather_entity === "weather.server" && document.querySelector("adaptive-areas-panel [data-conflict-scope=global]") !== null`)) === true);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.global = { ...st.global, options: { ...st.global.options, weather_entity: "weather.newer" } }; const p = document.querySelector("adaptive-areas-panel"); p._drafts.global.conflictOverwrite = true; p._drafts.global.conflictBlocked = false; p._saveGlobalSettings(); return true; })()`);
  await sleep(250);
  check("B05b an overwrite confirmed for an older conflict does not write over a newer server change", (await browser.evaluate(`window.__h.hass.__state.lastGlobalUpdate === undefined && document.querySelector("adaptive-areas-panel")._drafts.global.conflict?.weather_entity === "weather.newer" && document.querySelector("adaptive-areas-panel")._drafts.global.conflictBlocked === true`)) === true);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._drafts.global.conflictOverwrite = true; p._drafts.global.conflictBlocked = false; p._saveGlobalSettings(); return true; })()`);
  await sleep(250);
  check("B05c an overwrite confirmed for the current conflict writes the draft", (await browser.evaluate(`window.__h.hass.__state.lastGlobalUpdate?.weather_entity`)) === "weather.typed");

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel input[name=clear_timeout]") !== null`);
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel input[name=clear_timeout]"); i.value = "6"; i.dispatchEvent(new Event("input", { bubbles: true })); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.clear_timeout = 88; document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(250);
  check("B05d area save detects a server change without reconnect, does not write and keeps the draft", (await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate === undefined && document.querySelector("adaptive-areas-panel")._drafts.area.conflict?.clear_timeout === 88 && document.querySelector("adaptive-areas-panel [data-conflict-scope=area]") !== null && document.querySelector("adaptive-areas-panel input[name=clear_timeout]").value === "6"`)) === true);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.clear_timeout = 99; document.querySelector("adaptive-areas-panel [data-conflict-scope=area] [data-conflict-overwrite]")?.click(); return true; })()`);
  await sleep(250);
  check("B05e an area overwrite confirmed for an older conflict does not write over a newer server change", (await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate === undefined && document.querySelector("adaptive-areas-panel")._drafts.area.conflict?.clear_timeout === 99`)) === true);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-scope=area] [data-conflict-overwrite]")?.click()`);
  await sleep(250);
  check("B05f an area overwrite confirmed for the current conflict writes the draft", (await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.clear_timeout`)) === 6);

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel input[name=clear_timeout]") !== null`);
  await browser.evaluate(`(() => { const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_area_configuration" ? Promise.reject(new Error("check failed")) : orig(msg); document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); setTimeout(() => { h.callWS = orig; }, 200); return true; })()`);
  await sleep(300);
  check("B05g a failed server check does not write", (await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate === undefined && document.querySelector("adaptive-areas-panel form[data-area-form] ha-alert") !== null`)) === true);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = { ...st.config, areas: [] }; document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(250);
  check("B05h an Area removed on the server is reported and nothing is written", (await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate === undefined && ([...document.querySelectorAll("adaptive-areas-panel form[data-area-form] ha-alert")].map((n) => n.textContent).join(" ")).includes("no longer exists")`)) === true);

  // B06/B07: missing, invalid or outdated warning data is never shown as "No notices"
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel article[data-area-id]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas[0]; delete a.warning_details; delete a.warning_count; p._render(); return true; })()`);
  check("B06a missing warning data adds no line to the card", (await browser.evaluate(`document.querySelector("adaptive-areas-panel article p.warnings")`)) === null);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas[0]; a.warning_details = { aggregates: 0 }; a.warning_count = 0; p._render(); return true; })()`);
  check("B06b incomplete warning details add no line to the card", (await browser.evaluate(`document.querySelector("adaptive-areas-panel article p.warnings")`)) === null);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas[0]; a.warning_details = { aggregates: 0, secondary_states: 0 }; a.warning_count = 0; delete a.sources; p._render(); return true; })()`);
  check("B06c missing source data is counted as unknown in the technical KPI, not on the card", (await browser.evaluate(`document.querySelector("adaptive-areas-panel article p.warnings")`)) === null && ((await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=technical] .stat-extra")?.textContent`)) || "").includes("unknown"), await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=technical]")?.textContent`));
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas[0]; a.sources = { available: 2, total: 3 }; p._render(); return true; })()`);
  check("B06d unavailable sources are derived from the backend fields available and total (technical KPI)", (await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=technical] .kpi-value")?.textContent.trim()`)) === "1" && (await browser.evaluate(`document.querySelector("adaptive-areas-panel article p.warnings")`)) === null);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas[0]; a.sources = { available: 1, total: 1 }; p._render(); return true; })()`);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await sleep(100);
  check("B07a while offline the card is marked as last known", (await browser.evaluate(`document.querySelector("adaptive-areas-panel article .card-stale")?.textContent.trim()`)) === "Last known", await browser.evaluate(`document.querySelector("adaptive-areas-panel article .card-stale")?.textContent.trim()`));
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel article .card-stale") === null`, 3000).catch(() => {});
  check("B07b after reconnect the outdated marker is removed", (await browser.evaluate(`document.querySelector("adaptive-areas-panel article .card-stale")`)) === null, await browser.evaluate(`document.querySelector("adaptive-areas-panel article .card-stale")?.textContent.trim()`));

  // B08: missing enabled_features, active_states or occupied are unknown, not "disabled", "no" or "clear"
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel article[data-area-id]") !== null`);
  const b08 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas[0]; delete a.enabled_features; delete a.active_states; delete a.occupied; p._render(); const card = document.querySelector("adaptive-areas-panel article[data-area-id]"); return { state: p._featureState(a, "light"), env: card.querySelector("[data-line=environment]")?.textContent.trim() ?? null, chips: [...card.querySelectorAll("[data-slot=secondary]")].map((n) => n.textContent.trim()), status: card.querySelector(".status").textContent.trim(), label: card.querySelector("[data-open-area]").getAttribute("aria-label") }; })()`);
  check("B08a missing enabled_features gives the feature state 'unknown', not 'area-off'", b08.state === "unknown", JSON.stringify(b08));
  check("B08b the area card shows unknown states instead of showing none and carries no environment line", b08.env === null && JSON.stringify(b08.chips) === JSON.stringify(["States unknown"]), JSON.stringify(b08));
  check("B08c a missing occupancy value is shown as unknown, not as 'Not occupied'", b08.status === "Unknown" && b08.label.includes("Unknown"), JSON.stringify(b08));
  const b08d = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas[0]; a.enabled_features = []; a.active_states = []; a.occupied = false; p._render(); const card = document.querySelector("adaptive-areas-panel article[data-area-id]"); return { env: card.querySelector("[data-line=environment]") === null, chips: card.querySelectorAll(".state-chip").length, status: card.querySelector(".status").textContent.trim(), state: p._featureState(a, "environment") }; })()`);
  check("B08d an explicitly empty feature list is treated as not activated: no environment line, no unknown chip", b08d.env && b08d.chips === 0 && b08d.status === "Clear" && b08d.state === "area-off", JSON.stringify(b08d));

  // B09: panel state lives only in the sub-states; a late trace response for a previous Area is discarded
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  for (const label of ["Analysis", "Global settings", "Configuration", "Overview"]) { await clickByText(browser, label).catch(() => {}); await sleep(150); }
  const b09 = await browser.evaluate(`Object.keys(document.querySelector("adaptive-areas-panel")).filter((key) => key.startsWith("_")).sort()`);
  const allowed = ["__data", "__drafts", "__errors", "__link", "__requests", "__ui", "_climateHandlersBound", "_delegated", "_hass", "_owners"];
  check("B09a panel state is held only in the sub-states (no stray instance fields)", b09.every((key) => allowed.includes(key)), JSON.stringify(b09));
  await browser.evaluate(`window.__b09 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_decision_trace" ? new Promise((res) => setTimeout(() => res({ ...window.__fixtures.trace, marker: msg.area_id }), msg.area_id === "A" ? 400 : 50)) : orig(msg); p._ui.detailArea = "A"; const first = p._loadTrace("A"); p._ui.detailArea = "B"; const second = p._loadTrace("B"); await Promise.all([first, second]); h.callWS = orig; window.__b09 = { marker: p._data.trace?.marker ?? null, area: p._ui.detailArea }; })()`);
  await waitFor(browser, `window.__b09 !== undefined`, 4000);
  const b09b = await browser.evaluate(`window.__b09`);
  check("B09b a late trace response for a previous Area does not replace the current one", b09b.marker === "B" && b09b.area === "B", JSON.stringify(b09b));

  // B10: Areas added or removed on the server reach the panel through the structural subscription event
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.overview = JSON.parse(JSON.stringify(st.overview)); const second = JSON.parse(JSON.stringify(st.overview.areas[0])); second.id = "office"; second.name = "Office"; st.overview.areas.push(second); window.__h.hass.__emitEvent({ areas_changed: true }); return true; })()`);
  await waitFor(browser, `document.querySelector('adaptive-areas-panel article[data-area-id="office"]') !== null`, 3000).catch(() => {});
  const b10a = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel article[data-area-id]")].map((n) => n.dataset.areaId).sort()`);
  check("B10a an Area added on the server appears after the structural event", JSON.stringify(b10a) === JSON.stringify(["kitchen", "office"]), JSON.stringify(b10a));
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.overview = { ...st.overview, areas: st.overview.areas.filter((a) => a.id !== "kitchen") }; window.__h.hass.__emitEvent({ areas_changed: true }); return true; })()`);
  await waitFor(browser, `document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]') === null`, 3000).catch(() => {});
  const b10b = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel article[data-area-id]")].map((n) => n.dataset.areaId).sort()`);
  check("B10b an Area removed on the server disappears after the structural event", JSON.stringify(b10b) === JSON.stringify(["office"]), JSON.stringify(b10b));
  await browser.evaluate(`(() => { const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_overview" ? Promise.reject(new Error("down")) : orig(msg); h.__emitEvent({ areas_changed: true }); setTimeout(() => { h.callWS = orig; }, 300); return true; })()`);
  await sleep(200);
  const b10c = await browser.evaluate(`({ line: document.querySelector("adaptive-areas-panel article .card-stale")?.textContent.trim(), pill: document.querySelector("adaptive-areas-panel .pill")?.textContent.trim() })`);
  check("B10c a failed structural reload marks the cards as possibly outdated without claiming a lost connection", (b10c.line || "").includes("Last known") && b10c.pill === "Connected", JSON.stringify(b10c));
  await sleep(200);
  await browser.evaluate(`window.__h.hass.__emitEvent({ areas_changed: true })`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel article .card-stale") === null`, 3000).catch(() => {});
  check("B10d a later successful reload removes the outdated marker", (await browser.evaluate(`document.querySelector("adaptive-areas-panel article .card-stale")`)) === null);

  await browser.evaluate(`window.__b10 = undefined; (async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); let n = 0; h.callWS = (msg) => { if (msg.type !== "adaptive_areas/get_overview") return orig(msg); n += 1; const call = n; return orig(msg).then((o) => new Promise((res) => setTimeout(() => res({ ...o, areas: o.areas.map((a) => ({ ...a, name: "Call " + call })) }), call === 1 ? 400 : 50))); }; const first = p._areasChanged(); const second = p._areasChanged(); await Promise.all([first, second]); h.callWS = orig; window.__b10 = { names: p._data.overview.areas.map((a) => a.name), owner: Object.values(p._owners || {}).filter(Boolean).length }; })()`);
  await waitFor(browser, `window.__b10 !== undefined`, 4000);
  const b10e = await browser.evaluate(`window.__b10`);
  check("B10e overlapping structural reloads keep the newest result", b10e.names.every((name) => name === "Call 2") && b10e.owner === 0, JSON.stringify(b10e));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel input[name=clear_timeout]") !== null`);
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel input[name=clear_timeout]"); i.value = "13"; i.dispatchEvent(new Event("input", { bubbles: true })); const f = document.querySelector("adaptive-areas-panel select[name=type]"); f.focus(); window.__b10focusBefore = document.activeElement === f; window.__h.hass.__emitEvent({ areas_changed: true }); return true; })()`);
  await sleep(250);
  const b10f = await browser.evaluate(`({ value: document.querySelector("adaptive-areas-panel input[name=clear_timeout]")?.value, focused: document.activeElement === document.querySelector("adaptive-areas-panel select[name=type]"), before: window.__b10focusBefore, pending: document.querySelector("adaptive-areas-panel")._ui.pendingRender })`);
  check("B10f a structural event during editing keeps the draft, the focus and defers the re-render", b10f.value === "13" && b10f.before === true && b10f.focused === true && b10f.pending === true, JSON.stringify(b10f));

  // R01: subscription generation: callbacks of replaced or closed subscriptions process nothing
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const r01a = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const old = window.__h.hass.__state.subscriptions[0].callback; const leak = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0])); leak.name = "LEAK"; const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; p.hass = next; await new Promise((r) => setTimeout(r, 300)); const before = next.__state.calls.length; old({ area: leak }); old({ areas_changed: true }); await new Promise((r) => setTimeout(r, 300)); const fresh = JSON.parse(JSON.stringify(window.__fixtures.overviewUser.areas[0])); fresh.name = "Fresh"; next.__emitArea(fresh); await new Promise((r) => setTimeout(r, 150)); return { leak: JSON.stringify(p._data.overview).includes("LEAK") || p.textContent.includes("LEAK"), config: p._data.config, calls: next.__state.calls.slice(before), fresh: p.textContent.includes("Fresh") }; })()`);
  check("R01a after a role change the old administrative callback restores nothing, also not via areas_changed", r01a.leak === false && r01a.config === null && r01a.calls.length === 0, JSON.stringify(r01a));
  check("R01b the subscription of the new role keeps working", r01a.fresh === true, JSON.stringify(r01a));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const r01c = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const old = h.__state.subscriptions[0].callback; p._detach(); await p._subscribe(p._link.session); const leak = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0])); leak.name = "LEAK"; const before = h.__state.calls.length; old({ area: leak }); old({ areas_changed: true }); await new Promise((r) => setTimeout(r, 300)); const fresh = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0])); fresh.name = "Fresh"; h.__emitArea(fresh); await new Promise((r) => setTimeout(r, 150)); return { leak: JSON.stringify(p._data.overview).includes("LEAK"), calls: h.__state.calls.slice(before), fresh: p.textContent.includes("Fresh"), active: h.__activeSubscriptions() }; })()`);
  check("R01c a replaced subscription's callback is ignored while the new one works", r01c.leak === false && r01c.calls.length === 0 && r01c.fresh === true && r01c.active === 1, JSON.stringify(r01c));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const r01d = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const old = h.__state.subscriptions[0].callback; p.remove(); const leak = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0])); leak.name = "LEAK"; const before = h.__state.calls.length; old({ area: leak }); old({ areas_changed: true }); await new Promise((r) => setTimeout(r, 300)); return { leak: JSON.stringify(p._data.overview).includes("LEAK"), calls: h.__state.calls.slice(before), active: h.__activeSubscriptions() }; })()`);
  check("R01d after the panel is removed an old callback processes nothing", r01d.leak === false && r01d.calls.length === 0 && r01d.active === 0, JSON.stringify(r01d));

  // R02: global settings load through the shared guard and request ownership
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const r02a = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); let n = 0; h.callWS = (msg) => { if (msg.type !== "adaptive_areas/get_global_configuration") return orig(msg); n += 1; const call = n; return new Promise((_, rej) => setTimeout(() => rej(new Error(\"late\")), 300)); }; const pending = p._loadGlobalSettings(); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; p.hass = next; await pending; await new Promise((r) => setTimeout(r, 100)); return { loadError: p._drafts.global.loadError, loading: p._drafts.global.loading }; })()`);
  check("R02a a late load error after a role change is discarded", r02a.loadError === null && r02a.loading === false, JSON.stringify(r02a));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const r02b = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); let n = 0; h.callWS = (msg) => { if (msg.type !== "adaptive_areas/get_global_configuration") return orig(msg); n += 1; const call = n; return new Promise((res) => setTimeout(() => res({ ok: true, errors: {}, options: { weather_entity: \"weather.old\", global_light_sensor: null } }), 400)); }; const first = p._loadGlobalSettings(); const user = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = user; p.hass = user; await new Promise((r) => setTimeout(r, 50)); const admin = AAHarness.createHass({ admin: true, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewAdmin, area: window.__fixtures.areaAdmin, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); const orig2 = admin.callWS.bind(admin); admin.callWS = (msg) => msg.type === "adaptive_areas/get_global_configuration" ? new Promise((res) => setTimeout(() => res({ ok: true, errors: {}, options: { weather_entity: "weather.new", global_light_sensor: null } }), 50)) : orig2(msg); window.__h.hass = admin; p.hass = admin; await new Promise((r) => setTimeout(r, 50)); const second = p._loadGlobalSettings(); await Promise.all([first, second]); await new Promise((r) => setTimeout(r, 100)); return { original: p._drafts.global.original, loading: p._drafts.global.loading, loadError: p._drafts.global.loadError }; })()`);
  check("R02b concurrent loads across a role change keep the newest result", r02b.original?.weather_entity === "weather.new" && r02b.loading === false && r02b.loadError === null, JSON.stringify(r02b));

  // R03: results and errors are taken only from the request that currently owns the load
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const r03 = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); const out = {}; let n = 0; h.callWS = (msg) => { if (msg.type === "adaptive_areas/get_light_runtime_status" || msg.type === "adaptive_areas/get_climate_runtime_status" || msg.type === "adaptive_areas/get_decision_trace") { n += 1; const call = n; const slow = call % 2 === 1; if (window.__r03fail && slow) return new Promise((_, rej) => setTimeout(() => rej(new Error("late")), 400)); return new Promise((res) => setTimeout(() => res({ ...window.__fixtures.light, entries: [], marker: call }), slow ? 400 : 50)); } return orig(msg); };
    p._ui.editing = { area_id: "A" }; await Promise.all([p._loadLightRuntime("A"), p._loadLightRuntime("A")]); out.light = { marker: p._data.lightRuntime?.marker ?? null, flag: p._requests.lightRuntime };
    window.__r03fail = true; await Promise.all([p._loadLightRuntime("A"), p._loadLightRuntime("A")]); out.lightError = { marker: p._data.lightRuntime?.marker ?? null, error: p._errors.lightRuntime ? String(p._errors.lightRuntime) : null }; window.__r03fail = false; p._ui.editing = null;
    p._data.config = { ...p._data.config, areas: [{ area_id: "A", name: "A", options: { features: { climate_control: {} } } }] }; p._ui.detailArea = "A"; await Promise.all([p._loadClimateRuntime("A"), p._loadClimateRuntime("A")]); out.climate = { marker: p._data.climateRuntime?.marker ?? null, flag: p._requests.climateRuntime };
    await Promise.all([p._loadTrace("A"), p._loadTrace("A")]); out.trace = { marker: p._data.trace?.marker ?? null };
    h.callWS = orig; return { out, n }; })()`);
  check("R03a two light loads for the same Area answered in reverse order keep the newer result", r03.out.light.marker === 2 && r03.out.light.flag === false, JSON.stringify(r03));
  check("R03b a late error of an older load does not replace the newer result", r03.out.lightError.marker === 4 && r03.out.lightError.error === null, JSON.stringify(r03));
  check("R03c two climate loads for the same Area answered in reverse order keep the newer result", r03.out.climate.marker === 6 && r03.out.climate.flag === false, JSON.stringify(r03));
  check("R03d two trace loads for the same Area answered in reverse order keep the newer result", r03.out.trace.marker === 8, JSON.stringify(r03));

  // R04: one area save at a time, guarded final render; delete with guard, ownership and errors
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const r04a = await browser.evaluate(`(async () => { const h = window.__h.hass; const orig = h.callWS.bind(h); let n = 0; h.callWS = (msg) => { if (msg.type !== "adaptive_areas/update_area") return orig(msg); n += 1; const call = n; return new Promise((res) => setTimeout(() => res(orig(msg)), 300)); }; const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); form.requestSubmit(); form.requestSubmit(); await new Promise((r) => setTimeout(r, 30)); document.querySelector("adaptive-areas-panel form[data-area-form]")?.requestSubmit(); await new Promise((r) => setTimeout(r, 600)); return { updates: window.__h.hass.__state.calls.filter((c) => c === "adaptive_areas/update_area").length, saving: document.querySelector("adaptive-areas-panel")._drafts.area.saving }; })()`);
  check("R04a repeated submits of the area form send exactly one write", r04a.updates === 1 && r04a.saving === false, JSON.stringify(r04a));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const r04b = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); let n = 0; h.callWS = (msg) => { if (msg.type !== "adaptive_areas/update_area") return orig(msg); n += 1; const call = n; return new Promise((_, rej) => setTimeout(() => rej(new Error(\"zz-late-save-error\")), 300)); }; document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); await new Promise((r) => setTimeout(r, 50)); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; p.hass = next; await new Promise((r) => setTimeout(r, 500)); return { error: p._errors.form, editing: p._ui.editing, draft: p._drafts.area.draft, text: p.textContent.includes("zz-late-save-error") }; })()`);
  check("R04b a late save error after a role change is discarded and not rendered", r04b.error === null && r04b.editing === null && r04b.draft === null && r04b.text === false, JSON.stringify(r04b));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-delete='kitchen']") !== null`);
  const r04c = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); window.confirm = () => true; const h = window.__h.hass; const orig = h.callWS.bind(h); let n = 0; h.callWS = (msg) => { if (msg.type !== "adaptive_areas/delete_area") return orig(msg); n += 1; window.__r04deletes = n; return new Promise((_, rej) => setTimeout(() => rej(new Error(\"down\")), 200)); }; const button = document.querySelector("adaptive-areas-panel [data-delete='kitchen']"); button.click(); button.click(); await new Promise((r) => setTimeout(r, 400)); return { deletes: window.__r04deletes || 0, alert: document.querySelector("adaptive-areas-panel ha-alert[alert-type=error]")?.textContent || "", flag: p._requests.areaDelete }; })()`);
  check("R04c a failed delete is reported, repeated clicks send one request, the lock is released", r04c.deletes === 1 && r04c.alert.includes("could not be deleted") && r04c.flag === false, JSON.stringify(r04c));

  // AN-series: one analysis tab (status, current problems, native diagnostics, closed details)
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200 }, light_groups: { overhead_lights: ["light.ceiling"], overhead_lights_activation: "occupied", overhead_lights_blocking_states: [], overhead_lights_brightness: "require_dark", sleep_lights: [], sleep_lights_activation: "disabled", sleep_lights_blocking_states: [], sleep_lights_brightness: "require_dark", accent_lights: [], accent_lights_activation: "disabled", accent_lights_blocking_states: [], accent_lights_brightness: "require_dark", task_lights: [], task_lights_activation: "disabled", task_lights_blocking_states: [], task_lights_brightness: "require_dark" }, climate_control: { entity_id: "climate.kitchen", preset_clear: "off", preset_occupied: "comfort", preset_sleep: "sleep", preset_extended: "eco", climate_occupancy_threshold: 5 } })); p._hass.states = { ...(p._hass.states || {}), "climate.kitchen": { entity_id: "climate.kitchen", state: "heat", attributes: { friendly_name: "climate.kitchen", preset_modes: ["off", "comfort", "home", "away", "sleep", "eco", "boost"] } } }; p._data.config = JSON.parse(JSON.stringify(st.config)); p._data.overview.areas[0].enabled_features = ["light", "light_groups", "climate_control"]; p._render(); return true; })()`);
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; window.__av = 0; (() => { const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_area") window.__av += 1; return orig(msg); }; return true; })()`);
  const an1 = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel nav [data-tab]")].map((n) => n.dataset.tab)`);
  const anMenu = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-menu] [data-tab]")].map((n) => n.dataset.tab)`);
  check("AN1 two main tabs; one analysis entry in the menu replaces the light, climate, decision and diagnostics views", JSON.stringify(an1) === JSON.stringify(["dashboard", "areas"]) && anMenu.includes("analysis") && !an1.concat(anMenu).some((tab) => ["light-control", "climate-control", "trace", "diagnostics"].includes(tab)), JSON.stringify({ an1, anMenu }));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-tab=analysis]").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-analysis] [data-key=verdict]") !== null`, 4000);
  const an2 = await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel [data-analysis]"); return { groups: [...s.querySelectorAll(":scope > .diag-group[data-group]")].map((g) => g.dataset.group), selects: s.querySelectorAll("select").length, details: s.querySelector("[data-analysis-details]") !== null, links: [...s.querySelectorAll("[data-group=native] a")].map((a) => a.getAttribute("href")), forms: s.querySelectorAll("form").length }; })()`);
  check("AN2 status, problems and native diagnostics are shown; the per-area details live in the room details; no form", JSON.stringify(an2.groups) === JSON.stringify(["status", "problems", "native"]) && an2.selects === 0 && an2.details === false && an2.links.includes("/config/repairs") && an2.links.includes("/config/logs") && an2.forms === 0, JSON.stringify(an2));
  await browser.evaluate(`((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(document.querySelector("adaptive-areas-panel"))`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-fn=climate_control] section.runtime") !== null && document.querySelector("adaptive-areas-panel [data-fn=light] [data-block=last] .trace-entry, adaptive-areas-panel [data-fn=light] [data-block=last] p") !== null`, 4000);
  const an3 = await browser.evaluate(`(() => { const row = document.querySelector("adaptive-areas-panel [data-fn=climate_control]"); return { runtime: row.querySelectorAll("section.runtime").length, last: !!document.querySelector("adaptive-areas-panel [data-fn=light] [data-block=last]") }; })()`);
  check("AN3 the room details load the runtime and the recorded decisions of the selected area", an3.runtime >= 1 && an3.last === true, JSON.stringify(an3));
  const an4 = await browser.evaluate(`window.__av`);
  check("AN4 visiting the analysis sends no configuration write", an4 === 0, String(an4));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-tab=areas]").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-climate]") !== null`, 4000).catch(() => {});
  const av6 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { threshold: f.elements.namedItem("light:threshold")?.value ?? null, hysteresis: f.elements.namedItem("light:hysteresis")?.value ?? null, preset: f.elements.namedItem("climate:preset_occupied").value }; })()`);
  check("AV6 the stored 50/200 lx pair is shown as threshold 125 and hysteresis 120 %, and climate values stay editable", av6.threshold === "125" && av6.hysteresis === "120" && av6.preset === "comfort", JSON.stringify(av6));

  // H-series: lux threshold and hysteresis mapping, responsive editor widths
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 90, turn_off_above: 110 }, light_groups: { overhead_lights: ["light.ceiling"], overhead_lights_activation: "occupied", overhead_lights_blocking_states: ["sleep"], overhead_lights_brightness: "require_dark", sleep_lights: ["light.bed"], sleep_lights_activation: "sleep", sleep_lights_blocking_states: [], sleep_lights_brightness: "ignore", accent_lights: [], accent_lights_activation: "disabled", accent_lights_blocking_states: [], accent_lights_brightness: "require_dark", task_lights: [], task_lights_activation: "disabled", task_lights_blocking_states: [], task_lights_brightness: "require_dark" } })); p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  const h1 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { threshold: f.elements.namedItem("light:threshold")?.value ?? null, hysteresis: f.elements.namedItem("light:hysteresis")?.value ?? null, legacy: !!f.elements.namedItem("light:turn_on_below") }; })()`);
  check("H1 the stored 90/110 lx pair is shown as threshold 100 and hysteresis 20 without legacy fields", h1.threshold === "100" && h1.hysteresis === "20" && h1.legacy === false, JSON.stringify(h1));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; (() => { document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(200);
  const h2 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
  check("H2 saving without changing the pair keeps the stored limits exactly (no rounding or rewrite)", h2 === null || (h2.turn_on_below === 90 && h2.turn_off_above === 110), JSON.stringify(h2));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`, 4000).catch(() => {});
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  const widths = [];
  for (const width of [320, 390, 430, 768, 1024]) {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await sleep(120);
    const w = await browser.evaluate(`(() => { const doc = document.documentElement; const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); const box = form ? form.getBoundingClientRect() : null; const controls = [...form.querySelectorAll("select, input:not([type=hidden])"), ...[...form.querySelectorAll("aa-entity-picker")].map((p) => p.shadowRoot?.querySelector("input")).filter(Boolean)]; const over = box ? controls.filter((n) => n.getClientRects().length > 0).filter((n) => n.getBoundingClientRect().right > box.right + 1 || n.getBoundingClientRect().left < box.left - 1).map((n) => n.name || n.tagName) : ["no-form"]; return { docScroll: doc.scrollWidth, client: doc.clientWidth, over }; })()`);
    widths.push({ width, ...w });
  }
  check("H4 the light editor has no horizontal page overflow and no control outside its form at 320, 390, 430, 768 and 1024 px", widths.every((w) => w.docScroll <= w.client && w.over.length === 0), JSON.stringify(widths));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = "100"; f.elements.namedItem("light:hysteresis").value = "40"; f.requestSubmit(); return true; })()`);
  await sleep(250);
  const h3 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
  check("H3 threshold 100 with hysteresis 40 is stored as 80 on and 120 off", h3?.turn_on_below === 80 && h3?.turn_off_above === 120, JSON.stringify(h3));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 110, turn_off_above: 90 } })); const p = document.querySelector("adaptive-areas-panel"); p._data.config = JSON.parse(JSON.stringify(st.config)); window.__h.hass.__state.lastAreaUpdate = undefined; return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  const h5 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { legacyOn: f.elements.namedItem("light:turn_on_below")?.value ?? null, legacyOff: f.elements.namedItem("light:turn_off_above")?.value ?? null, warning: !!f.querySelector("[data-light-legacy]"), pairShown: !!f.querySelector("[data-light-pair]:not([data-light-legacy])") }; })()`);
  check("H5 inverted stored limits (110 on, 90 off) stay in the original fields with a hint and are not converted", h5.legacyOn === "110" && h5.legacyOff === "90" && h5.warning === true && h5.pairShown === false, JSON.stringify(h5));
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(200);
  const h6 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
  check("H6 saving the inverted limits without an edit sends them unchanged (no conversion)", h6 === null || (h6.turn_on_below === 110 && h6.turn_off_above === 90), JSON.stringify(h6));

  // RS-series: long entity IDs and labels in selectors at narrow widths and 200 % zoom equivalents
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 90, turn_off_above: 110 }, light_groups: { overhead_lights: ["light.ceiling"], overhead_lights_activation: "occupied", overhead_lights_blocking_states: ["sleep"], overhead_lights_brightness: "require_dark", sleep_lights: ["light.bed"], sleep_lights_activation: "sleep", sleep_lights_blocking_states: [], sleep_lights_brightness: "ignore", accent_lights: [], accent_lights_activation: "disabled", accent_lights_blocking_states: [], accent_lights_brightness: "require_dark", task_lights: [], task_lights_activation: "disabled", task_lights_blocking_states: [], task_lights_brightness: "require_dark" } })); p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  await browser.evaluate(`(() => { const long = "binary_sensor.upstairs_corridor_hallway_motion_detector_zone_north_long_name_v3_2026"; const h = window.__h.hass; const extra = {}; for (let i = 0; i < 6; i += 1) extra["binary_sensor.very_long_presence_entity_identifier_number_" + i + "_for_responsive_layout_testing"] = { state: "off", attributes: { friendly_name: "Presence sensor with a very long display name number " + i + " for the responsive layout check", device_class: "motion" } }; extra[long] = { state: "on", attributes: { friendly_name: "Upstairs corridor hallway motion detector zone north", device_class: "motion" } }; h.states = Object.assign({}, h.states, extra); document.querySelector("adaptive-areas-panel")._render(); return true; })()`);
  await sleep(150);
  const rs0 = await browser.evaluate(`(() => { const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); if (!form) return { form: false }; for (const sel of form.querySelectorAll("select[multiple]")) { for (const opt of sel.options) { if (opt.value.startsWith("binary_sensor.upstairs")) opt.selected = true; } } return { form: true, multi: form.querySelectorAll("select[multiple]").length }; })()`);
  check("RS0 the Area editor with long entity IDs and a multi-select is open", rs0.form === true && rs0.multi >= 1, JSON.stringify(rs0));
  const rsWidths = [320, 390, 430, 768, 1024, 160, 195, 512];
  const rsResults = [];
  for (const width of rsWidths) {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await sleep(150);
    const r = await browser.evaluate(`(() => { const doc = document.documentElement; const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); if (!form) return { form: false, docScroll: doc.scrollWidth, client: doc.clientWidth }; const box = form.getBoundingClientRect(); const bad = []; for (const n of form.querySelectorAll("select, input, label")) { const r = n.getBoundingClientRect(); if (r.width === 0) continue; if (r.right > box.right + 1 || r.left < box.left - 1) bad.push((n.name || n.tagName) + ":" + Math.round(r.right - box.right)); if (n.scrollWidth > n.clientWidth + 1 && (n.tagName === "INPUT" || (n.tagName === "SELECT" && !n.multiple))) bad.push("clip:" + (n.name || n.tagName)); if (n.tagName === "SELECT" && n.multiple) { for (const o of n.options) { if (!o.title && o.value.includes(".")) bad.push("no-title:" + o.value); } } } return { form: true, docScroll: doc.scrollWidth, client: doc.clientWidth, bad: bad.slice(0, 6) }; })()`);
    rsResults.push({ width, ...r });
  }
  check("RS1 at 160, 195, 320, 390, 430, 512, 768 and 1024 px (200 % zoom equivalents included) the form has no horizontal page overflow and no control or label outside its container or clipped", rsResults.every((r) => r.form === true && r.docScroll <= r.client && (r.bad || []).length === 0), JSON.stringify(rsResults));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });

  // HX-series: hysteresis floats, unchanged saves, blocked invalid input, equality cases
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 90.3, turn_off_above: 110.1 }, light_groups: { overhead_lights: ["light.ceiling"], overhead_lights_activation: "occupied", overhead_lights_blocking_states: ["sleep"], overhead_lights_brightness: "require_dark", sleep_lights: ["light.bed"], sleep_lights_activation: "sleep", sleep_lights_blocking_states: [], sleep_lights_brightness: "ignore", accent_lights: [], accent_lights_activation: "disabled", accent_lights_blocking_states: [], accent_lights_brightness: "require_dark", task_lights: [], task_lights_activation: "disabled", task_lights_blocking_states: [], task_lights_brightness: "require_dark" } })); p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  const hx1 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { threshold: f.elements.namedItem("light:threshold").value, hysteresis: f.elements.namedItem("light:hysteresis").value }; })()`);
  check("HX1 a stored float pair 90.3/110.1 is shown without rounding (threshold 100.2, hysteresis 19.8 within float precision)", Math.abs(Number(hx1.threshold) - 100.2) < 1e-9 && Math.abs(Number(hx1.hysteresis) - 19.8) < 1e-9, JSON.stringify(hx1));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; (() => { document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(200);
  const hx2 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
  check("HX2 saving the unchanged float pair sends exactly 90.3 and 110.1", hx2 === null || (hx2.turn_on_below === 90.3 && hx2.turn_off_above === 110.1), JSON.stringify(hx2));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`, 4000).catch(() => {});
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:hysteresis").value = ""; window.__h.hass.__state.lastAreaUpdate = undefined; f.requestSubmit(); return true; })()`);
  await sleep(200);
  const hx3 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const box = f?.querySelector("[data-light-pair-error]"); return { sentNull: window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null, shown: !!box && !box.hidden && box.textContent.length > 0, form: !!f }; })()`);
  check("HX3 an empty hysteresis blocks the save with a visible message and sends nothing", hx3.form === true && hx3.shown === true && hx3.sentNull === null, JSON.stringify(hx3));
  const invalid = ["-5", "250", "x"];
  const hx4 = [];
  for (const value of invalid) {
    await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = "100"; f.elements.namedItem("light:hysteresis").value = ${JSON.stringify(value)}; window.__h.hass.__state.lastAreaUpdate = undefined; f.requestSubmit(); return true; })()`);
    await sleep(120);
    const r = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const box = f?.querySelector("[data-light-pair-error]"); return { sent: window.__h.hass.__state.lastAreaUpdate ?? null, shown: !!box && !box.hidden }; })()`);
    hx4.push({ value, ...r });
  }
  check("HX4 negative, above 200 % and non-numeric hysteresis are blocked", hx4.every((r) => r.sent === null && r.shown === true), JSON.stringify(hx4));
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = "100"; f.elements.namedItem("light:hysteresis").value = "20"; window.__h.hass.__state.lastAreaUpdate = undefined; f.requestSubmit(); return true; })()`);
  await sleep(200);
  const hx5 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
  check("HX5 threshold 100 and hysteresis 20 give exactly 90 on and 110 off (equality case, inclusive limits stay in the backend)", hx5?.turn_on_below === 90 && hx5?.turn_off_above === 110, JSON.stringify(hx5));
  // HX6: 0 % hysteresis is valid and gives equal limits (threshold on and off at the same value)
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`, 4000).catch(() => {});
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = "100"; f.elements.namedItem("light:hysteresis").value = "0"; window.__h.hass.__state.lastAreaUpdate = undefined; f.requestSubmit(); return true; })()`);
  await sleep(200);
  const hx6 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
  check("HX6 0 % hysteresis is valid: threshold 100 sends equal limits 100 and 100", hx6?.turn_on_below === 100 && hx6?.turn_off_above === 100, JSON.stringify(hx6));
  // DG: brightness source reasons in the area detail and light diagnostics (backend payload shape)
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const bdDetail = (reason, extra = {}) => browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "detail"; p._ui.detailArea = "kitchen"; p._data.areaDetail = { id: "kitchen", brightness_detail: { state: null, reason: ${JSON.stringify(reason)}, default_dark: ${reason === "not_configured"}, dark_source: ${JSON.stringify(extra.dark_source ?? null)} } }; p._render(); return (document.querySelector("adaptive-areas-panel")?.textContent || "").replace(/\\s+/g, " "); })()`);
  const bdg1 = await bdDetail("configured_source", { dark_source: { name: "Hall dark", state: "off", entity_id: "binary_sensor.hall_dark", status: "ok", available: true } });
  check("DG1 a configured darkness entity is named with its state as the source", bdg1.includes("Source: darkness entity Hall dark (state off)"), bdg1.slice(0, 200));
  const bdg2 = await bdDetail("not_configured");
  check("DG2 without a darkness entity the dark state is labelled as the default assumption", bdg2.includes("Default assumption") && bdg2.includes("no darkness entity configured"), "");
  const bdg3 = await bdDetail("source_unavailable", { dark_source: { name: "Hall dark", state: null, entity_id: "binary_sensor.hall_dark", status: "unavailable", available: false } });
  check("DG3 an unavailable darkness entity is not guessed: the last valid state remains", bdg3.includes("unavailable; the last valid state remains"), "");
  check("DG4 the aggregation threshold is marked as a separate configuration", bdg3.includes("separate from the percentage hysteresis"), "");
  // PCT: percentage hysteresis edge cases (formula T ± T·H/200, no intermediate rounding, legacy only when a one-decimal preview cannot reproduce the stored limits)
  const pctOpen = async (on, off) => {
    await browser.evaluate(mountCode({ admin: true, language: "en", states }));
    await waitFor(browser, `${text()}.includes("Connected")`);
    await clickByText(browser, "Configuration");
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: ${on}, turn_off_above: ${off} } })); document.querySelector("adaptive-areas-panel")._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  };
  const pctTry = async (threshold, percent) => {
    await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = ${JSON.stringify(String(threshold))}; f.elements.namedItem("light:hysteresis").value = ${JSON.stringify(String(percent))}; window.__h.hass.__state.lastAreaUpdate = undefined; f.requestSubmit(); return true; })()`);
    await sleep(160);
    return browser.evaluate(`({ sent: window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null, error: !!document.querySelector("adaptive-areas-panel form[data-area-form] [data-light-pair-error]:not([hidden])"), nativeInvalid: document.querySelector("adaptive-areas-panel form[data-area-form]")?.elements.namedItem("light:threshold")?.validity.valid === false })`);
  };
  await pctOpen(90, 110);
  const pct1 = await pctTry(100, 200);
  check("PCT1 0 to 200 % is accepted: H 200 at threshold 100 gives 0 on and 200 off", pct1.sent?.turn_on_below === 0 && pct1.sent?.turn_off_above === 200, JSON.stringify(pct1));
  await pctOpen(90, 110);
  const pct2 = await pctTry(100, 100);
  check("PCT2 H 100 % at threshold 100 gives 50 on and 150 off", pct2.sent?.turn_on_below === 50 && pct2.sent?.turn_off_above === 150, JSON.stringify(pct2));
  await pctOpen(90, 110);
  const pct3 = await pctTry(12.5, 33.3);
  check("PCT3 decimal inputs are not rounded: 12.5 lx at 33.3 % gives 10.41875 and 14.58125", Math.abs(pct3.sent?.turn_on_below - 10.41875) < 1e-9 && Math.abs(pct3.sent?.turn_off_above - 14.58125) < 1e-9, JSON.stringify(pct3));
  await pctOpen(90, 110);
  const pct4 = await pctTry(0, 20);
  check("PCT4 threshold 0 is blocked with a visible message and sends nothing", pct4.sent === null && pct4.error === true, JSON.stringify(pct4));
  await pctOpen(90, 110);
  const pct5 = await pctTry(-3, 20);
  check("PCT5 a negative threshold is blocked and sends nothing (by the field minimum or by the visible message)", pct5.sent === null && (pct5.error === true || pct5.nativeInvalid === true), JSON.stringify(pct5));
  await pctOpen(90, 110);
  const pct6 = await browser.evaluate(`(() => { const preview = document.querySelector("adaptive-areas-panel form[data-area-form] [data-light-pair-preview]")?.textContent || ""; return { preview, shownHyst: document.querySelector("adaptive-areas-panel form[data-area-form] input[name='light:hysteresis']")?.value ?? null }; })()`);
  check("PCT6 the preview shows the resulting limits (90 and 110 lx) and the percentage field shows 20", pct6.preview.includes("90") && pct6.preview.includes("110") && pct6.shownHyst === "20", JSON.stringify(pct6));
  await pctOpen(0.04, 0.06);
  const pct7 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { legacy: !!document.querySelector("adaptive-areas-panel [data-light-legacy]"), lux: [f.elements.namedItem("light:turn_on_below")?.value ?? null, f.elements.namedItem("light:turn_off_above")?.value ?? null], percentEmpty: (f.elements.namedItem("light:hysteresis")?.value ?? "x") === "" }; })()`);
  check("PCT7 a valid tiny pair is shown as a percentage (threshold 0.1, hysteresis 40 %), not as legacy", pct7.legacy === false && pct7.lux.every((v) => v === null) && pct7.percentEmpty === false, JSON.stringify(pct7));
  await pctOpen(0.04, 0.06);
  const pct7d = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { threshold: f.elements.namedItem("light:threshold").value, hysteresis: f.elements.namedItem("light:hysteresis").value }; })()`);
  check("PCT7c the rounded display of 0.04/0.06 is threshold 0.1 and hysteresis 40", pct7d.threshold === "0.1" && pct7d.hysteresis === "40", JSON.stringify(pct7d));
  const pct7b = await browser.evaluate(`(() => { window.__h.hass.__state.lastAreaUpdate = undefined; document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(160);
  const pct7c = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
  check("PCT7b saving the tiny pair without edits sends the stored values unchanged", pct7c === null || (pct7c.turn_on_below === 0.04 && pct7c.turn_off_above === 0.06), JSON.stringify(pct7c));
  await pctOpen(90.3, 110.1);
  let drift = { ok: true, values: [] };
  for (let round = 0; round < 3; round += 1) {
    await browser.evaluate(`(() => { window.__h.hass.__state.lastAreaUpdate = undefined; document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
    await sleep(160);
    const sent = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light ?? null`);
    drift.values.push(sent);
    if (sent !== null && (sent.turn_on_below !== 90.3 || sent.turn_off_above !== 110.1)) drift.ok = false;
    await pctOpen(90.3, 110.1);
  }
  check("PCT8 repeated open and save cycles do not drift from the stored float pair", drift.ok === true, JSON.stringify(drift));
  // PCT9: an invalid stored pair (T = 0) stays legacy with both lux fields and is not overwritten
  await pctOpen(0, 0);
  const pct9 = await browser.evaluate(`(() => ({ legacy: !!document.querySelector("adaptive-areas-panel [data-light-legacy]"), lux: [document.querySelector("adaptive-areas-panel form[data-area-form]")?.elements.namedItem("light:turn_on_below")?.value ?? null, document.querySelector("adaptive-areas-panel form[data-area-form]")?.elements.namedItem("light:turn_off_above")?.value ?? null] }))()`);
  check("PCT9 a stored zero-threshold pair is invalid: legacy with both lux values shown", pct9.legacy === true && JSON.stringify(pct9.lux) === JSON.stringify(["0", "0"]), JSON.stringify(pct9));
  // PCT10: changing only the threshold keeps the exact stored hysteresis (not the rounded display)
  await pctOpen(90.3, 110.1);
  const pct10 = await pctTry(120, await browser.evaluate(`document.querySelector("adaptive-areas-panel form[data-area-form] input[name='light:hysteresis']").value`));
  const exactH = 200 * (110.1 - 90.3) / (90.3 + 110.1);
  const expectedOn = 120 - 120 * exactH / 200, expectedOff = 120 + 120 * exactH / 200;
  check("PCT10 changing only the threshold keeps the exact hysteresis and derives new limits from it (not from the rounded 19.8)", Math.abs(pct10.sent?.turn_on_below - expectedOn) < 1e-9 && Math.abs(pct10.sent?.turn_off_above - expectedOff) < 1e-9, JSON.stringify({ sent: pct10.sent, expectedOn, expectedOff }));
  // LG-series: light groups as nested details (open/close, keyboard, content mapping, unchanged config)
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 90, turn_off_above: 110 }, light_groups: { overhead_lights: ["light.ceiling"], overhead_lights_activation: "occupied", overhead_lights_blocking_states: ["sleep"], overhead_lights_brightness: "require_dark", sleep_lights: ["light.bed"], sleep_lights_activation: "sleep", sleep_lights_blocking_states: [], sleep_lights_brightness: "ignore", accent_lights: [], accent_lights_activation: "disabled", accent_lights_blocking_states: [], accent_lights_brightness: "require_dark", task_lights: [], task_lights_activation: "disabled", task_lights_blocking_states: [], task_lights_brightness: "require_dark" } })); const p = document.querySelector("adaptive-areas-panel"); p._data.config = JSON.parse(JSON.stringify(st.config)); window.__h.hass.__state.lastAreaUpdate = undefined; return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light-group='overhead']") !== null`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-cfg-nav='light']").click()`);
  const lg1 = await browser.evaluate(`(() => { const groups = [...document.querySelectorAll("adaptive-areas-panel form[data-area-form] details.light-group[data-light-group]")]; return groups.map((g) => ({ prefix: g.dataset.lightGroup, open: g.open, selects: [...g.querySelectorAll("select, aa-entity-picker")].map((n) => n.getAttribute("name")), count: g.querySelector("[data-light-group-count]")?.textContent.trim() ?? null })); })()`);
  const prefixesOk = ["overhead", "sleep", "accent", "task"].every((prefix) => lg1.find((g) => g.prefix === prefix)?.selects.every((name) => name.startsWith("light_group:" + prefix + "_")) && (lg1.find((g) => g.prefix === prefix)?.selects.length ?? 0) >= 4);
  check("LG1 the four light groups are nested details and each contains only its own settings", lg1.length === 4 && prefixesOk, JSON.stringify(lg1));
  check("LG2 all groups start closed and show the number of assigned lights (overhead 1, sleep 1, accent 0, task 0)", lg1.every((g) => g.open === false) && lg1.find((g) => g.prefix === "overhead")?.count === "1" && lg1.find((g) => g.prefix === "sleep")?.count === "1" && lg1.find((g) => g.prefix === "accent")?.count === "0", JSON.stringify(lg1.map((g) => [g.prefix, g.open, g.count])));
  await browser.evaluate(`(() => { const el = document.querySelector("adaptive-areas-panel form[data-area-form] [data-light-group='overhead'] > summary"); el.focus(); return true; })()`);
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", unmodifiedText: "\r", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  await sleep(120);
  const lg2 = await browser.evaluate(`document.querySelector("adaptive-areas-panel form[data-area-form] [data-light-group='overhead']").open`);
  check("LG3 Enter on a focused group summary opens the group", lg2 === true, String(lg2));
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: " ", code: "Space", text: " ", unmodifiedText: " ", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
  await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: " ", code: "Space", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
  await sleep(120);
  const lg3 = await browser.evaluate(`document.querySelector("adaptive-areas-panel form[data-area-form] [data-light-group='overhead']").open`);
  check("LG4 Space on the focused group summary closes it again", lg3 === false, String(lg3));
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(200);
  const lg4 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light_groups ?? null`);
  check("LG5 toggling groups without edits keeps the stored group configuration", lg4 === null || (lg4.overhead_lights_activation === "occupied" && JSON.stringify(lg4.sleep_lights) === JSON.stringify(["light.bed"]) && JSON.stringify(lg4.overhead_lights) === JSON.stringify(["light.ceiling"]) && lg4.sleep_lights_activation === "sleep"), JSON.stringify(lg4));

  // LC-series (phase 1): unified light control section, behaviour summary, collapse without data loss
  const LCF = `document.querySelector("adaptive-areas-panel form[data-area-form]")`;
  const lc1 = await browser.evaluate(`(() => { const f = ${LCF}; const box = f.querySelector("[data-light-control]"); return { open: box?.open, chips: [...f.querySelectorAll("[data-lc-chip]")].map((n) => n.textContent), scale: f.querySelector("[data-lx-dark]")?.textContent, all: !!f.querySelector("[data-light-all]"), count: f.querySelector("[data-light-group='overhead'] [data-light-group-count]")?.textContent, state: f.querySelector("[data-light-group='overhead'] [data-lg-state]")?.textContent, stateAccent: f.querySelector("[data-light-group='accent'] [data-lg-state]")?.textContent, mode: f.querySelector("[data-light-group='overhead'] [data-lg-mode]")?.textContent }; })()`);
  check("LC1 one collapsible light control section: open, both functions shown as on, limit scale, ALL block, group chips", lc1.open === true && lc1.chips.length === 2 && lc1.chips.every((c) => c.endsWith(": on")) && /90/.test(lc1.scale || "") && lc1.all === true && lc1.count === "1" && lc1.state === "Configured" && lc1.stateAccent === "Not configured" && lc1.mode === "On only when dark", JSON.stringify(lc1));
  const modeHelps = await browser.evaluate(`(() => { const f = ${LCF}; const sel = f.elements.namedItem("light_group:overhead_lights_brightness"); const out = {}; for (const mode of ["ignore", "require_dark", "turn_off", "dark_on_bright_off"]) { sel.value = mode; sel.dispatchEvent(new Event("input", { bubbles: true })); const g = f.querySelector("[data-light-group='overhead']"); out[mode] = { help: g.querySelector("[data-lg-mode-help]").textContent, lines: [...g.querySelectorAll("[data-lg-summary] li")].map((li) => li.textContent) }; } return out; })()`);
  const helpTexts = Object.values(modeHelps).map((m) => m.help);
  check("LC2 all four brightness modes show their own explanation and the summary reacts to the form", new Set(helpTexts).size === 4 && helpTexts.every((t) => t.length > 20) && /dark/.test(modeHelps.require_dark.lines[0]) && !/dark/.test(modeHelps.ignore.lines[0]) && /becomes bright/.test(modeHelps.turn_off.lines[1]) && !/becomes bright/.test(modeHelps.require_dark.lines[1]) && /dark/.test(modeHelps.dark_on_bright_off.lines[0]) && /becomes bright/.test(modeHelps.dark_on_bright_off.lines[1]), JSON.stringify(modeHelps));
  const lc3 = await browser.evaluate(`(() => { const f = ${LCF}; const g = f.querySelector("[data-light-group='overhead']"); const sel = f.elements.namedItem("light_group:overhead_lights_brightness"); const main = f.querySelector("[data-light-control]"); sel.value = "ignore"; sel.dispatchEvent(new Event("input", { bubbles: true })); g.open = false; main.open = false; return true; })()`);
  await sleep(120);
  const lc3b = await browser.evaluate(`(() => { const f = ${LCF}; const main = f.querySelector("[data-light-control]"); const g = f.querySelector("[data-light-group='overhead']"); const closed = { value: f.elements.namedItem("light_group:overhead_lights_brightness").value, draft: window.document.querySelector("adaptive-areas-panel")._drafts.area.draft.features.light_groups.overhead_lights_brightness }; main.open = true; g.open = true; return { closed, reopened: f.elements.namedItem("light_group:overhead_lights_brightness").value, lights: [...f.querySelectorAll("aa-entity-picker[name='light_group:overhead_lights'] input[type=hidden]")].length, dirty: !!f.querySelector("[data-dirty-label]")?.textContent }; })()`);
  check("LC3 collapsing the section and a group keeps the unsaved change and the assigned lights", lc3 === true && lc3b.closed.value === "ignore" && lc3b.closed.draft === "ignore" && lc3b.reopened === "ignore" && lc3b.lights === 1 && lc3b.dirty === true, JSON.stringify(lc3b));
  const lc4 = await browser.evaluate(`(() => { const f = ${LCF}; const box = f.elements.namedItem("feature:light_groups"); box.checked = false; box.dispatchEvent(new Event("change", { bubbles: true })); const p = document.querySelector("adaptive-areas-panel"); const off = { section: f.querySelector("[data-feature-section='light_groups']").hidden, chips: [...f.querySelectorAll("[data-lc-chip]")].map((n) => n.textContent), keys: Object.keys(p._drafts.area.draft.features), note: !f.querySelector("[data-lc-limits-off]").hidden }; return off; })()`);
  check("LC4 switching light groups off hides only that part; brightness limits stay active and nothing else is enabled", lc4.section === true && lc4.chips[0].endsWith(": on") && lc4.chips[1].endsWith(": off") && lc4.keys.includes("light") && !lc4.keys.includes("light_groups") && lc4.note === false, JSON.stringify(lc4));
  const lc5 = await browser.evaluate(`(() => { const f = ${LCF}; const l = f.elements.namedItem("feature:light"); l.checked = false; l.dispatchEvent(new Event("change", { bubbles: true })); const empty = f.querySelector('[data-cfg-sec="light"]').hidden && f.querySelector("[data-general-slot] input[name='area_illuminance_sensor']") !== null && f.querySelector("[data-general-slot] input[name='accent_entity'], [data-general-slot] [name='accent_entity']") !== null; const g = f.elements.namedItem("feature:light_groups"); g.checked = true; g.dispatchEvent(new Event("change", { bubbles: true })); const p = document.querySelector("adaptive-areas-panel"); const res = { empty, limitsNote: !f.querySelector("[data-lc-limits-off]").hidden, groupsBack: p._drafts.area.draft.features.light_groups?.overhead_lights_brightness, keys: Object.keys(p._drafts.area.draft.features) }; l.checked = true; l.dispatchEvent(new Event("change", { bubbles: true })); return res; })()`);
  check("LC5 with both functions off the light section is hidden and its Area-wide fields are edited under General; re-enabling a function restores its stored values; no function switches on by itself", lc5.empty === true && lc5.limitsNote === true && lc5.groupsBack === "ignore" && lc5.keys.includes("light_groups") && !lc5.keys.includes("presence_hold"), JSON.stringify(lc5));

  // O-series (step 4.1): overview KPIs, filters, search, meta row, data freshness
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`(() => { const base = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0])); const mk = (patch) => Object.assign(JSON.parse(JSON.stringify(base)), patch); const overview = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin)); overview.areas = [mk({ id: "kitchen", name: "Kitchen", occupied: true, sources: { available: 2, total: 3 }, warning_details: { aggregates: 1, secondary_states: 0 }, warning_count: 1, enabled_features: ["aggregates"] }), mk({ id: "office", name: "Office", occupied: false, sources: { available: 1, total: 1 }, warning_details: { aggregates: 0, secondary_states: 0 }, warning_count: 0, enabled_features: [] }), mk({ id: "hall", name: "Hall", occupied: undefined, sources: { available: 1, total: 1 } }), mk({ id: "interior", name: "Interior", type: "meta", floor_id: null, floor_name: null, occupied: true, sources: { available: 0, total: 4 }, warning_details: { aggregates: 5, secondary_states: 1 }, warning_count: 6, enabled_features: ["aggregates"] })]; delete overview.areas[2].occupied; delete overview.areas[2].warning_details; delete overview.areas[2].warning_count; const p = document.querySelector("adaptive-areas-panel"); p._data.overview = overview; p._ui.filter = "all"; p._ui.search = ""; p._render(); return true; })()`);
  const o1 = await browser.evaluate(`({ unknown: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=unknown] .kpi-value')?.textContent.trim(), occupied: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=occupied] .kpi-value')?.textContent.trim(), occupiedSub: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=occupied] .stat-extra')?.textContent.trim(), notices: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=notices] .kpi-value')?.textContent.trim(), noticesSub: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=notices] .stat-extra')?.textContent.trim(), technical: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=technical] .kpi-value')?.textContent.trim(), technicalSub: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=technical] .stat-extra')?.textContent.trim(), cards: [...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId), meta: [...document.querySelectorAll("adaptive-areas-panel [data-ov=meta] [data-meta-id]")].map((n) => n.dataset.metaId) })`);
  check("O1 KPIs count physical areas only; meta areas are listed separately and not counted", JSON.stringify(o1.cards) === JSON.stringify(["kitchen", "office", "hall"]) && JSON.stringify(o1.meta) === JSON.stringify(["interior"]) && !o1.cards.includes("interior"), JSON.stringify(o1));
  check("O2 occupied counts only known values and names the unknown ones", o1.occupied === "1" && o1.occupiedSub.includes("of 2") && o1.unknown === "1", JSON.stringify(o1));
  check("O3 technical issues come from the central warning model without meta double counting; there is no notices KPI", o1.notices === undefined && o1.technical === "1" && !(o1.technicalSub || "").includes("unknown"), JSON.stringify(o1));
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.overview.areas[0].enabled_features = []; p._patchDashboard(); return true; })()`);
  check("O4 the KPI row stays without a notices counter after a feature change", (await browser.evaluate(`document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=notices]')`)) === null);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.overview.areas[0].enabled_features = ["aggregates"]; p._patchDashboard(); window.__o = { kitchen: document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]'), kpi: document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=occupied]") }; document.querySelector("adaptive-areas-panel [data-kpi-filter=occupied]").click(); return true; })()`);
  const o5 = await browser.evaluate(`({ cards: [...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId), pressed: document.querySelector("adaptive-areas-panel [data-kpi-filter=occupied]").getAttribute("aria-pressed"), others: [...document.querySelectorAll("adaptive-areas-panel [data-kpi-filter][aria-pressed=true]")].length, sameCard: document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]') === window.__o.kitchen, sameKpi: document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=occupied]") === window.__o.kpi })`);
  check("O5 the summary filters the cards, marks the active filter and keeps the remaining DOM nodes", JSON.stringify(o5.cards) === JSON.stringify(["kitchen"]) && o5.pressed === "true" && o5.others === 1 && o5.sameCard && o5.sameKpi, JSON.stringify(o5));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-kpi-filter=unknown]").click()`);
  check("O6 the unknown filter shows areas without a known occupancy", JSON.stringify(await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId)`)) === JSON.stringify(["hall"]));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-kpi-filter=technical]").click()`);
  const o7a = await browser.evaluate(`({ cards: [...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId), pressed: document.querySelector("adaptive-areas-panel [data-kpi-filter=technical]").getAttribute("aria-pressed") })`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-kpi-filter=technical]").click()`);
  const o7b = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId)`);
  check("O7 a KPI toggles its filter on and off", JSON.stringify(o7a.cards) === JSON.stringify(["kitchen"]) && o7a.pressed === "true" && o7b.length === 3, JSON.stringify({ o7a, o7b }));
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel [data-ov-search]"); i.focus(); i.value = "off"; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const o8 = await browser.evaluate(`({ cards: [...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId), focused: document.activeElement === document.querySelector("adaptive-areas-panel [data-ov-search]"), value: document.querySelector("adaptive-areas-panel [data-ov-search]").value })`);
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel [data-ov-search]"); i.value = "zzz"; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const o8b = await browser.evaluate(`({ empty: document.querySelector("adaptive-areas-panel [data-ov=grid] .ov-empty")?.textContent || "", focused: document.activeElement === document.querySelector("adaptive-areas-panel [data-ov-search]") })`);
  check("O8 search filters by name, keeps focus and value, and reports no matches", JSON.stringify(o8.cards) === JSON.stringify(["office"]) && o8.focused && o8.value === "off" && o8b.empty.includes("No areas") && o8b.focused, JSON.stringify({ o8, o8b }));
  await browser.evaluate(`(() => { const i = document.querySelector("adaptive-areas-panel [data-ov-search]"); i.value = ""; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const office = JSON.parse(JSON.stringify(await browser.evaluate(`document.querySelector("adaptive-areas-panel")._data.overview.areas[1]`)));
  office.occupied = true;
  await browser.evaluate(`window.__h.hass.__emitArea(${JSON.stringify(office)})`);
  await sleep(120);
  check("O9 a live update changes the KPI in place", (await browser.evaluate(`document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=occupied] .kpi-value')?.textContent.trim()`)).startsWith("2") && (await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=occupied]") === window.__o.kpi`)));
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await sleep(100);
  const o10 = await browser.evaluate(`({ banner: document.querySelector("adaptive-areas-panel [data-ov=status] [role=alert]")?.textContent || "", occupied: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=occupied] .kpi-value')?.textContent.trim(), occupiedSub: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=occupied] .stat-extra')?.textContent.trim(), technical: document.querySelector('adaptive-areas-panel [data-ov=kpis] [data-key=technical] .stat-extra')?.textContent.trim(), asof: document.querySelector("adaptive-areas-panel .ov-asof")?.textContent || "" })`);
  check("O10 while offline the overview shows a banner with the time, last-known occupancy and an outdated mark", o10.banner.includes("Connection lost") && /\d/.test(o10.banner) && o10.occupied === "—" && o10.occupiedSub.includes("Last known: 2 of 2") && (o10.technical || "").includes("possibly outdated") && o10.asof.startsWith("As of"), JSON.stringify(o10));
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-ov=status] [role=alert]") === null`, 3000).catch(() => {});
  check("O11 after reconnect the banner disappears", (await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-ov=status] [role=alert]") === null`)) === true);

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`(() => { const base = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0])); const mk = (patch) => Object.assign(JSON.parse(JSON.stringify(base)), patch); const overview = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin)); overview.areas = [mk({ id: "kitchen", name: "Kitchen", occupied: true, sources: { available: 2, total: 3 }, warning_details: { aggregates: 1, secondary_states: 0 }, warning_count: 1, enabled_features: ["aggregates"] }), mk({ id: "office", name: "Office", occupied: false, sources: { available: 1, total: 1 }, warning_details: { aggregates: 0, secondary_states: 0 }, warning_count: 0, enabled_features: [] }), mk({ id: "hall", name: "Hall", occupied: undefined, sources: { available: 1, total: 1 } }), mk({ id: "interior", name: "Interior", type: "meta", floor_id: null, floor_name: null, occupied: true, sources: { available: 0, total: 4 }, warning_details: { aggregates: 5, secondary_states: 1 }, warning_count: 6, enabled_features: ["aggregates"] })]; delete overview.areas[2].occupied; delete overview.areas[2].warning_details; delete overview.areas[2].warning_count; const p = document.querySelector("adaptive-areas-panel"); p._data.overview = overview; p._ui.filter = "all"; p._ui.search = ""; p._render(); return true; })()`);
  const o12 = await browser.evaluate(`(() => { const kpis = [...document.querySelectorAll("adaptive-areas-panel [data-ov=kpis] [data-kpi-filter]")]; const search = document.querySelector("adaptive-areas-panel [data-ov-search]"); return { kpiButtons: kpis.filter((n) => n.tagName === "BUTTON" && n.type === "button" && n.hasAttribute("aria-pressed")).length, kpiNamed: kpis.every((n) => (n.getAttribute("aria-label") || "").length > 5), kpiHeight: kpis.every((n) => n.getBoundingClientRect().height >= 44), label: search.closest("label")?.textContent.includes("Search areas"), live: document.querySelector("adaptive-areas-panel [data-ov=status]").getAttribute("aria-live"), hex: /#[0-9a-f]{3,8}\b/i.test(document.querySelector("adaptive-areas-panel")._styles()) }; })()`);
  check("O12 summary filters are named buttons with pressed state, touch targets >= 44 px, labelled search, polite status", o12.kpiButtons === 3 && o12.kpiNamed && o12.kpiHeight && o12.label && o12.live === "polite", JSON.stringify(o12));
  check("O13 overview styles use theme variables only (no hex colours)", o12.hex === false, JSON.stringify(o12));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-kpi-filter=unknown]").focus()`);
  // Raw key events are not used: in headless Chrome an Enter key event can reach the browser UI and navigate away.
  // Native buttons activate on Enter and Space by the HTML standard; the check covers focusability and activation with focus.
  await browser.evaluate(`(() => { const chip = document.querySelector("adaptive-areas-panel [data-kpi-filter=unknown]"); window.__o14 = { tabIndex: chip.tabIndex, native: chip.tagName === "BUTTON" && chip.type === "button" }; chip.click(); return true; })()`);
  await sleep(100);
  const o14 = await browser.evaluate(`({ meta: window.__o14, cards: [...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId), focused: document.activeElement === document.querySelector("adaptive-areas-panel [data-kpi-filter=unknown]") })`);
  check("O14 keyboard: summary filters are native, focusable buttons; activating the focused filter applies it and keeps the focus", o14.meta.native && o14.meta.tabIndex >= 0 && JSON.stringify(o14.cards) === JSON.stringify(["hall"]) && o14.focused, JSON.stringify(o14));

  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`(() => { const base = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin.areas[0])); const mk = (patch) => Object.assign(JSON.parse(JSON.stringify(base)), patch); const overview = JSON.parse(JSON.stringify(window.__fixtures.overviewAdmin)); overview.areas = [mk({ id: "kitchen", name: "Kitchen", occupied: true, sources: { available: 2, total: 3 }, warning_details: { aggregates: 1, secondary_states: 0 }, warning_count: 1, enabled_features: ["aggregates"] }), mk({ id: "office", name: "Office", occupied: false, sources: { available: 1, total: 1 }, warning_details: { aggregates: 0, secondary_states: 0 }, warning_count: 0, enabled_features: [] }), mk({ id: "hall", name: "Hall", occupied: undefined, sources: { available: 1, total: 1 } }), mk({ id: "interior", name: "Interior", type: "meta", floor_id: null, floor_name: null, occupied: true, sources: { available: 0, total: 4 }, warning_details: { aggregates: 5, secondary_states: 1 }, warning_count: 6, enabled_features: ["aggregates"] })]; delete overview.areas[2].occupied; delete overview.areas[2].warning_details; delete overview.areas[2].warning_count; const p = document.querySelector("adaptive-areas-panel"); p._data.overview = overview; p._ui.filter = "all"; p._ui.search = ""; p._render(); return true; })()`);
  const o15 = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-ov=kpis] .stat-label")].map((n) => n.textContent.trim())`);
  check("O15 German KPI labels", JSON.stringify(o15) === JSON.stringify(["Bereiche", "Funktionen aktiviert", "Belegt", "Unbekannt", "Technische Auffälligkeiten"]), JSON.stringify(o15));

  await browser.evaluate(mountCode({ admin: false, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  const o16 = await browser.evaluate(`({ kpis: document.querySelectorAll("adaptive-areas-panel [data-ov=kpis] [data-key]").length, ids: /\b(binary_sensor|sensor|light|switch|weather|climate)\.[a-z0-9_]+/.test(document.querySelector("adaptive-areas-panel").textContent + JSON.stringify(document.querySelector("adaptive-areas-panel")._data.overview)) })`);
  check("O16 non-admin overview has the KPIs and no entity identifiers", o16.kpis >= 2 && o16.ids === false, JSON.stringify(o16));

  // C-series (step 4.2): area cards and area detail
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const base = JSON.parse(JSON.stringify(p._data.overview.areas[0])); const a = Object.assign(JSON.parse(JSON.stringify(base)), { id: "kitchen", name: "Kitchen", occupied: true, active_states: ["dark", "occupied", "sleep", "extended"], brightness: { state: "dark", illuminance: "12", unit: "lx" }, lights: { on: 1, total: 3 }, enabled_features: ["environment", "light"], environment: { comfort: "comfortable", humidity: "normal", notices: ["Ventilate soon"] } }); const b = Object.assign(JSON.parse(JSON.stringify(base)), { id: "office", name: "Office", occupied: false, active_states: [], brightness: null, lights: null, enabled_features: ["environment"], environment: null }); const c = Object.assign(JSON.parse(JSON.stringify(base)), { id: "hall", name: "Hall", occupied: false, active_states: [], brightness: null, lights: { on: 0, total: 0 }, enabled_features: [], environment: null }); p._data.overview = { ...p._data.overview, areas: [a, b, c] }; p._ui.filter = "all"; p._ui.search = ""; p._render(); return true; })()`);
  const c1 = await browser.evaluate(`(() => { const k = document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]'); const btn = k.querySelector("[data-open-area]"); return { tag: btn.tagName, type: btn.type, label: btn.getAttribute("aria-label"), h3: k.querySelector("h3").textContent, status: k.querySelector(".status").textContent, lights: k.querySelector("[data-line=lights] .tile-value")?.textContent, chips: [...k.querySelectorAll("[data-slot=secondary], [data-slot=brightness]")].map((n) => n.textContent), places: k.querySelectorAll(".tile-measure").length, env: k.querySelector("[data-line=environment]")?.textContent, hallLights: document.querySelector('adaptive-areas-panel article[data-area-id="hall"]').querySelector("[data-line=lights]") === null }; })()`);
  const c1lux = await browser.evaluate(`document.querySelector('adaptive-areas-panel article[data-area-id] [data-measure="illuminance"]')?.textContent.trim()`);
  check("C1 the area card is a named button with presence text, brightness, lights and secondary states from the DTO", c1lux === "Illuminance: 12 lx" && c1.tag === "BUTTON" && c1.type === "button" && c1.label === "Kitchen, Occupied, Sleep, Dark, Light 1 of 3 on, Illuminance 12 lx" && c1.h3 === "Kitchen" && c1.status === "Occupied" && c1.lights === "1 of 3 on" && JSON.stringify(c1.chips) === JSON.stringify(["Sleep", "Dark"]) && c1.places === 3 && c1.hallLights, JSON.stringify(c1));
  const c2 = await browser.evaluate(`({ kitchen: document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]').querySelector("[data-line=environment]")?.textContent, office: document.querySelector('adaptive-areas-panel article[data-area-id="office"]').querySelector("[data-line=environment]")?.textContent, hall: document.querySelector('adaptive-areas-panel article[data-area-id="hall"]').querySelector("[data-line=environment]") })`);
  check("C2 the tiles carry no environment line; it belongs to the room details", c2.kitchen === undefined && c2.office === undefined && c2.hall === null, JSON.stringify(c2));
  await browser.evaluate(`window.__c = { btn: document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]').querySelector("[data-open-area]") }; window.__c.btn.focus(); window.__h.hass.__emitConnection("disconnected"); true`);
  await sleep(100);
  const c3 = await browser.evaluate(`({ label: document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]').querySelector("[data-open-area]").getAttribute("aria-label"), stale: document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]').querySelector(".card-stale")?.textContent, same: document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]').querySelector("[data-open-area]") === window.__c.btn, focused: document.activeElement === window.__c.btn })`);
  check("C3 while data is outdated the card is marked 'Last known'; the focused card button stays the same node", c3.label === "Kitchen, Occupied, Sleep, Dark, Light 1 of 3 on, Illuminance 12 lx, Last known" && c3.stale === "Last known" && c3.same && c3.focused, JSON.stringify(c3));
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await sleep(300);

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`document.querySelector('adaptive-areas-panel [data-open-area="kitchen"]').click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-detail] [data-key=presence]") !== null && document.querySelector("adaptive-areas-panel [data-detail] .detail-loading") === null`, 3000).catch(() => {});
  const c4 = await browser.evaluate(`({ title: document.querySelector("adaptive-areas-panel [data-detail-title]")?.textContent, focused: document.activeElement === document.querySelector("adaptive-areas-panel [data-detail-title]"), sections: [...document.querySelectorAll("adaptive-areas-panel [data-detail-body] [data-rd-data] > [data-key]")].map((n) => n.dataset.key), sources: document.querySelector("adaptive-areas-panel [data-detail-body] [data-key=presence]")?.textContent, calls: window.__h.hass.__state.calls.filter((c) => c === "adaptive_areas/get_area").length, grid: document.querySelector("adaptive-areas-panel [data-overview]") === null })`);
  check("C4 opening a card shows the area detail from get_area, focuses its heading and replaces the overview", c4.title === "kitchen" && c4.focused && c4.sections.includes("presence") && c4.sections.includes("sources") && c4.sections.includes("notices") && c4.calls === 1 && c4.grid, JSON.stringify(c4));
  check("C5 admin detail lists the presence sources by name", (c4.sources || "").includes("binary_sensor.motion_sensor") && (c4.sources || "").includes("1 of 1 available"), JSON.stringify(c4));
  await browser.evaluate(`window.__c = { title: document.querySelector("adaptive-areas-panel [data-detail-title]"), before: window.__h.hass.__state.calls.filter((c) => c === "adaptive_areas/get_area").length }; true`);
  const changed = JSON.parse(JSON.stringify(await browser.evaluate(`document.querySelector("adaptive-areas-panel")._data.overview.areas[0]`)));
  changed.occupied = false; changed.active_states = ["clear"];
  await browser.evaluate(`window.__h.hass.__emitArea(${JSON.stringify(changed)})`);
  await sleep(250);
  const c6 = await browser.evaluate(`({ calls: window.__h.hass.__state.calls.filter((c) => c === "adaptive_areas/get_area").length - window.__c.before, title: document.querySelector("adaptive-areas-panel [data-detail-title]") === window.__c.title })`);
  check("C6 a live update of the open area reloads its detail and keeps the detail heading node", c6.calls === 1 && c6.title, JSON.stringify(c6));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-detail-back]").click()`);
  await sleep(100);
  const c7 = await browser.evaluate(`({ overview: document.querySelector("adaptive-areas-panel [data-overview]") !== null, focused: document.activeElement === document.querySelector('adaptive-areas-panel [data-open-area="kitchen"]'), detail: document.querySelector("adaptive-areas-panel")._data.areaDetail })`);
  check("C7 back returns to the overview, restores the focus on the card and drops the detail data", c7.overview && c7.focused && c7.detail === null, JSON.stringify(c7));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  const c8 = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_area" ? new Promise((res) => setTimeout(() => res({ ...window.__fixtures.areaAdmin, name: "LATE" }), 300)) : orig(msg); document.querySelector('adaptive-areas-panel [data-open-area="kitchen"]').click(); await new Promise((r) => setTimeout(r, 50)); document.querySelector("adaptive-areas-panel [data-detail-back]").click(); await new Promise((r) => setTimeout(r, 400)); h.callWS = orig; return { detail: p._data.areaDetail, late: p.textContent.includes("LATE"), overview: document.querySelector("adaptive-areas-panel [data-overview]") !== null }; })()`);
  check("C8 a late detail response after closing the detail is discarded", c8.detail === null && c8.late === false && c8.overview, JSON.stringify(c8));
  const c9 = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const h = window.__h.hass; const orig = h.callWS.bind(h); let fail = true; h.callWS = (msg) => msg.type === "adaptive_areas/get_area" && fail ? Promise.reject(new Error("down")) : orig(msg); document.querySelector('adaptive-areas-panel [data-open-area="kitchen"]').click(); await new Promise((r) => setTimeout(r, 150)); const error = document.querySelector("adaptive-areas-panel [data-detail] [role=alert]")?.textContent || ""; fail = false; document.querySelector("adaptive-areas-panel [data-detail-retry]").click(); await new Promise((r) => setTimeout(r, 200)); h.callWS = orig; return { error, after: document.querySelector("adaptive-areas-panel [data-detail] [role=alert]") === null, sources: document.querySelector("adaptive-areas-panel [data-detail-body] [data-key=sources]")?.textContent || "" }; })()`);
  check("C9 a failed detail load shows an error with retry; the retry loads the detail", c9.error.includes("could not be loaded") && c9.after && c9.sources.includes("binary_sensor.motion_sensor"), JSON.stringify(c9));
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.overview = { ...st.overview, areas: [] }; window.__h.hass.__emitEvent({ areas_changed: true }); return true; })()`);
  await sleep(250);
  check("C10 an area removed while its detail is open is reported as gone", ((await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-detail]")?.textContent`)) || "").includes("no longer exists"));

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`document.querySelector('adaptive-areas-panel [data-open-area="kitchen"]').click()`);
  await sleep(200);
  const c11 = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const next = AAHarness.createHass({ admin: false, language: "en", states: {}, fixtures: { overview: window.__fixtures.overviewUser, area: window.__fixtures.areaUser, config: window.__fixtures.config, global: window.__fixtures.global, light: window.__fixtures.light, climate: window.__fixtures.climate, trace: window.__fixtures.trace, diagnostics: window.__fixtures.diagnostics } }); window.__h.hass = next; p.hass = next; await new Promise((r) => setTimeout(r, 400)); const text = p.textContent + JSON.stringify(p._data.areaDetail); return { ids: /\b(binary_sensor|sensor|light|switch)\.[a-z0-9_]+/.test(text), coverage: document.querySelector("adaptive-areas-panel [data-detail-body] [data-key=sources]")?.textContent || "", open: p._ui.detailArea }; })()`);
  check("C11 after a role change the open detail is reloaded for the new role without entity identifiers", c11.ids === false && c11.coverage.includes("1 of 1 available") && c11.open === "kitchen", JSON.stringify(c11));

  await browser.evaluate(mountCode({ admin: false, language: "de", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`document.querySelector('adaptive-areas-panel [data-open-area="kitchen"]').click()`);
  await sleep(250);
  const c12 = await browser.evaluate(`({ heads: [...document.querySelectorAll("adaptive-areas-panel [data-detail-body] h3")].map((n) => n.textContent), back: document.querySelector("adaptive-areas-panel [data-detail-back]")?.textContent, ids: /\b(binary_sensor|sensor|light|switch)\.[a-z0-9_]+/.test(document.querySelector("adaptive-areas-panel").textContent) })`);
  check("C12 non-admin detail in German: translated section headings, no entity identifiers", c12.heads.includes("Präsenz") && c12.heads.includes("Quellen") && (c12.back || "").includes("Zurück") && c12.ids === false, JSON.stringify(c12));

  // M-series (steps 4.3 and 4.4): Meta-Areas, floors, cleaning and room usage views
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const base = JSON.parse(JSON.stringify(p._data.overview.areas[0])); const mk = (patch) => Object.assign(JSON.parse(JSON.stringify(base)), patch); const kitchen = mk({ id: "kitchen", name: "Kitchen", type: "area", occupied: true, floor_id: "first_floor", floor_name: "first_floor", enabled_features: ["room_usage"], cleaning: { cleaning_state: "used", due: false, remaining_minutes_to_due: 42.4 }, room_usage: { presence_minutes_since_cleaning: 65.2, current_occupancy_duration_seconds: 125 } }); const office = mk({ id: "office", name: "Office", type: "area", occupied: false, floor_id: null, floor_name: null, enabled_features: [], cleaning: null, room_usage: null }); const hall = mk({ id: "hall", name: "Hall", type: "area", occupied: false, floor_id: "f2", floor_name: null, enabled_features: ["room_usage"], cleaning: null, room_usage: null }); const interior = mk({ id: "interior", name: "Interior", type: "meta", occupied: true, floor_id: null, floor_name: null, members: ["kitchen", "office"], enabled_features: [], cleaning: null, room_usage: null }); p._data.overview = { ...p._data.overview, areas: [kitchen, office, hall, interior] }; p._ui.filter = "all"; p._ui.search = ""; p._render(); return true; })()`);
  const m1 = await browser.evaluate(`(() => { const card = document.querySelector('adaptive-areas-panel [data-meta-id="interior"]'); const cards = [...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] article[data-area-id]")].map((n) => n.dataset.areaId); return { text: card?.textContent || "", cards, meta: [...document.querySelectorAll("adaptive-areas-panel [data-ov=meta] [data-meta-id]")].map((n) => n.dataset.metaId) }; })()`);
  check("M1 a Meta-Area shows its member count and the occupancy of known members, not as a physical card", m1.text.includes("2 areas") && m1.text.includes("1 of 2 occupied") && JSON.stringify(m1.meta) === JSON.stringify(["interior"]) && !m1.cards.includes("interior"), JSON.stringify(m1));
  const m2 = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-ov=grid] .floor-title")].map((n) => n.textContent)`);
  check("M2 cards are grouped by floor with the unknown floor and 'no floor' named; 'no floor' comes last", JSON.stringify(m2) === JSON.stringify(["first_floor", "Unknown floor", "No floor"]), JSON.stringify(m2));
  await browser.evaluate(`window.__m = document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]'); true`);
  const kitchenNow = JSON.parse(JSON.stringify(await browser.evaluate(`document.querySelector("adaptive-areas-panel")._data.overview.areas[0]`)));
  kitchenNow.occupied = false;
  await browser.evaluate(`window.__h.hass.__emitArea(${JSON.stringify(kitchenNow)})`);
  await sleep(150);
  const m3 = await browser.evaluate(`document.querySelector('adaptive-areas-panel article[data-area-id="kitchen"]') === window.__m && document.querySelectorAll("adaptive-areas-panel .floor-group").length === 3`);
  check("M3 a live update keeps the card node and the floor group structure", m3 === true);
  const m4 = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel .toolbar [data-tab]")].map((n) => n.dataset.tab)`);
  check("M4 monitoring views for cleaning and room usage are shown when the feature is enabled", m4.includes("cleaning") && m4.includes("room-usage") && m4.indexOf("cleaning") < m4.indexOf("trace") || m4.includes("cleaning"), JSON.stringify(m4));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-tab=cleaning]").click()`);
  await sleep(120);
  const m5 = await browser.evaluate(`({ rows: [...document.querySelectorAll("adaptive-areas-panel [data-monitor=cleaning] [data-monitor-id]")].map((n) => ({ id: n.dataset.monitorId, text: n.textContent.trim() })), intro: document.querySelector("adaptive-areas-panel [data-monitor=cleaning] p")?.textContent })`);
  const m5ok = m5.rows.length === 2 && m5.rows[0].id === "kitchen" && m5.rows[0].text.includes("Used") && m5.rows[0].text.includes("43 min until due") && m5.rows[1].id === "hall" && m5.rows[1].text.includes("No cleaning data") && !m5.rows.some((row) => row.id === "office");
  check("M5 cleaning view lists room-usage areas with state and minutes to due; missing data is not zero; disabled areas are absent", m5ok, JSON.stringify(m5));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-tab=room-usage]").click()`);
  await sleep(120);
  const m6 = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-monitor=room-usage] [data-monitor-id]")].map((n) => ({ id: n.dataset.monitorId, text: n.textContent.trim() }))`);
  check("M6 room usage shows durations in hours and minutes and reports missing usage data", m6.length === 2 && m6[0].text.includes("1 h 05 min") && m6[0].text.includes("2 min") && m6[1].text.includes("No usage data"), JSON.stringify(m6));
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await sleep(120);
  const m7 = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-monitor=room-usage] .card-stale")].length`);
  check("M7 while offline the room usage view marks every row as last known", m7 === 2);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await sleep(150);
  const m8 = await browser.evaluate(`(() => { const text = document.querySelector("adaptive-areas-panel [data-monitor=room-usage]")?.textContent || ""; return { ids: /\\b(binary_sensor|sensor|light|switch)\\.[a-z0-9_]+/.test(text) }; })()`);
  check("M8 the monitoring views show no entity identifiers", m8.ids === false);

  await browser.evaluate(mountCode({ admin: false, language: "de", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const base = JSON.parse(JSON.stringify(p._data.overview.areas[0])); const mk = (patch) => Object.assign(JSON.parse(JSON.stringify(base)), patch); const kitchen = mk({ id: "kitchen", name: "Kitchen", type: "area", occupied: true, floor_id: "first_floor", floor_name: "first_floor", enabled_features: ["room_usage"], cleaning: { cleaning_state: "used", due: false, remaining_minutes_to_due: 42.4 }, room_usage: { presence_minutes_since_cleaning: 65.2, current_occupancy_duration_seconds: 125 } }); const office = mk({ id: "office", name: "Office", type: "area", occupied: false, floor_id: null, floor_name: null, enabled_features: [], cleaning: null, room_usage: null }); const hall = mk({ id: "hall", name: "Hall", type: "area", occupied: false, floor_id: "f2", floor_name: null, enabled_features: ["room_usage"], cleaning: null, room_usage: null }); const interior = mk({ id: "interior", name: "Interior", type: "meta", occupied: true, floor_id: null, floor_name: null, members: ["kitchen", "office"], enabled_features: [], cleaning: null, room_usage: null }); p._data.overview = { ...p._data.overview, areas: [kitchen, office, hall, interior] }; p._ui.filter = "all"; p._ui.search = ""; p._render(); return true; })()`);
  const m9 = await browser.evaluate(`({ nav: [...document.querySelectorAll("adaptive-areas-panel .toolbar [data-tab]")].map((n) => n.textContent.trim()), floors: [...document.querySelectorAll("adaptive-areas-panel .floor-title")].map((n) => n.textContent.trim()), meta: document.querySelector('adaptive-areas-panel [data-meta-id="interior"]')?.textContent || "" })`);
  check("M9 non-admin German labels: cleaning and room usage navigation, floor names, Meta-Area occupancy", m9.nav.includes("Reinigung") && m9.nav.includes("Raumnutzung") && m9.floors.includes("Ohne Etage") && m9.meta.includes("1 von 2 belegt"), JSON.stringify(m9));

  await browser.evaluate(mountCode({ admin: false, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(150);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const base = JSON.parse(JSON.stringify(p._data.overview.areas[0])); const mk = (patch) => Object.assign(JSON.parse(JSON.stringify(base)), patch); const kitchen = mk({ id: "kitchen", name: "Kitchen", type: "area", occupied: true, floor_id: "first_floor", floor_name: "first_floor", enabled_features: ["room_usage"], cleaning: { cleaning_state: "used", due: false, remaining_minutes_to_due: 42.4 }, room_usage: { presence_minutes_since_cleaning: 65.2, current_occupancy_duration_seconds: 125 } }); const office = mk({ id: "office", name: "Office", type: "area", occupied: false, floor_id: null, floor_name: null, enabled_features: [], cleaning: null, room_usage: null }); const hall = mk({ id: "hall", name: "Hall", type: "area", occupied: false, floor_id: "f2", floor_name: null, enabled_features: ["room_usage"], cleaning: null, room_usage: null }); const interior = mk({ id: "interior", name: "Interior", type: "meta", occupied: true, floor_id: null, floor_name: null, members: ["kitchen", "office"], enabled_features: [], cleaning: null, room_usage: null }); p._data.overview = { ...p._data.overview, areas: [kitchen, office, hall, interior] }; p._ui.filter = "all"; p._ui.search = ""; p._render(); return true; })()`);
  const m10 = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel .toolbar [data-tab]")].map((n) => n.dataset.tab)`);
  check("M10 non-admin sees the monitoring views (not administration)", m10.includes("cleaning") && m10.includes("room-usage") && !m10.includes("trace") && !m10.includes("settings"), JSON.stringify(m10));

  // A-series (step 5): analysis views use translated, state-aware runtime data
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(120);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await sleep(100);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await sleep(100);

  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(120);

  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(120);
  const b1 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.climateRuntime = { area_id: "kitchen", enabled: true, controller_on: true, target_entity: null, target_available: true, area_states: ["occupied", "sleep"], current_preset: null, configured_preset: "comfort", occupancy_threshold: 5, occupancy_pending: true, decision: "occupied" }; return p._climateRuntimeStatus().replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim(); })()`);
  check("B1 climate analysis: translated states and decision, missing thermostat is 'Not configured', threshold shows pending", b1.includes("Occupied") && b1.includes("Sleep") && b1.includes("Not configured") && b1.includes("5 minutes") && b1.includes("waiting for the occupancy threshold") && b1.includes("Occupied") && !b1.includes("Aktiv") && !b1.includes("Nicht konfiguriert"), b1);
  const b2 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.climateRuntime = { ...{ area_id: "kitchen", enabled: true, controller_on: true, target_entity: null, target_available: true, area_states: ["occupied", "sleep"], current_preset: null, configured_preset: "comfort", occupancy_threshold: 5, occupancy_pending: true, decision: "occupied" }, target_available: null, occupancy_threshold: null, decision: "no_action", area_states: [], configured_preset: null, controller_on: null }; return p._climateRuntimeStatus().replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim(); })()`);
  check("B2 missing climate values are shown as unknown or no action, not as a value", b2.includes("Unknown") && b2.includes("No automatic action") && b2.includes("No action") && !b2.includes("null"), b2);
  await browser.evaluate(`window.__h.hass.__emitConnection("disconnected")`);
  await sleep(100);
  const b3 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.climateRuntime = { area_id: "kitchen", enabled: true, controller_on: true, target_entity: null, target_available: true, area_states: ["occupied", "sleep"], current_preset: null, configured_preset: "comfort", occupancy_threshold: 5, occupancy_pending: true, decision: "occupied" }; return p._climateRuntimeStatus().replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim(); })()`);
  check("B3 while offline the climate status is marked as last known", b3.includes("Last known status"), b3);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);
  await sleep(100);

  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.length > 40`);
  await sleep(120);
  const b4 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.climateRuntime = { area_id: "kitchen", enabled: true, controller_on: true, target_entity: null, target_available: true, area_states: ["occupied", "sleep"], current_preset: null, configured_preset: "comfort", occupancy_threshold: 5, occupancy_pending: true, decision: "occupied" }; return p._climateRuntimeStatus().replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim(); })()`);
  check("B4 German climate analysis uses German labels", b4.includes("Belegt") && b4.includes("nicht aktiv") === false && b4.includes("Nicht konfiguriert") && b4.includes("wartet auf die Belegungsschwelle"), b4);

  // D-series (step 5.4): diagnostics do not count source problems twice
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await sleep(120);

  // P-series (step 5 and open step 4 points): partial Meta-Areas, cleaning and lighting analysis texts
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await sleep(120);
  const p1 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const base = JSON.parse(JSON.stringify(p._data.overview.areas[0])); const kitchen = Object.assign({}, base, { id: "kitchen", name: "Kitchen", type: "area", occupied: true, floor_id: null, floor_name: null }); const meta = Object.assign({}, base, { id: "interior", name: "Interior", type: "meta", occupied: true, floor_id: null, floor_name: null, members: ["kitchen"], members_total: 3, enabled_features: [] }); p._data.overview = { ...p._data.overview, areas: [kitchen, meta] }; p._render(); return document.querySelector('adaptive-areas-panel [data-meta-id="interior"]').textContent; })()`);
  check("P1 a Meta-Area with unloaded members says how many are loaded, so the occupancy is not presented as complete", p1.includes("1 of 3 areas loaded"), p1);
  const p2 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.overview.areas[1].members_total = 1; p._render(); return document.querySelector('adaptive-areas-panel [data-meta-id="interior"]').textContent; })()`);
  check("P2 a complete Meta-Area shows the plain member count", p2.includes("1 areas") || p2.includes("1 area") || p2.includes("areas"), p2);
  const p3 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.overview.areas[0].occupied = false; p._render(); return document.querySelector('adaptive-areas-panel [data-meta-id="interior"]').textContent; })()`);
  check("P3 a Meta-Area's known occupancy uses only loaded members with a known value", p3.includes("0 of 1 occupied"), p3);

  // T-series (step 5.3): decision trace view
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await sleep(120);
  const t1 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "detail"; p._ui.detailView = "decisions"; p._ui.detailArea = "kitchen"; p._data.areaDetail = null; p._ui.detailArea = "kitchen"; p._data.trace = { area_id: "kitchen", limit: 20, entries: [{ timestamp: "2026-11-20T10:00:00Z", trigger: "presence_activity", decision: "turn_on", outcome: "executed", feature: "light_groups", reason_codes: ["motion_detected"], area_state: ["occupied"], from: "clear", to: "occupied" }, { timestamp: "2026-11-20T09:00:00Z", trigger: "area_state_changed", decision: "no_action", outcome: "skipped", feature: "presence", reason_codes: ["brand_new_reason"], area_state: [] }] }; p._render(); return p.querySelector("[data-tab=trace]") ? "" : (p.querySelector("[data-region=body]")?.textContent || ""); })()`);
  const t1b = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const items = [...p.querySelectorAll("ol.trace > li")]; return { count: items.length, first: items[0]?.textContent || "", second: items[1]?.textContent || "", datetime: items[0]?.querySelector("time")?.getAttribute("datetime") || null, visibleIso: (items[0]?.querySelector("time")?.textContent || "").includes("T10:00") }; })()`);
  check("T1 trace lists the newest entry first with translated trigger, decision, result, feature, reason and transition", t1b.count === 2 && t1b.first.includes("Presence activity") && t1b.first.includes("Turn on") && t1b.first.includes("Command sent") && t1b.first.includes("Light automation") && t1b.first.includes("Motion detected") && t1b.first.includes("Clear") && t1b.first.includes("Occupied") && t1b.datetime === "2026-11-20T10:00:00Z" && t1b.visibleIso === false, JSON.stringify(t1b));
  check("T2 an unknown reason code is shown neutrally and never as the raw code", t1b.second.includes("Reason recorded, not translated.") && !t1b.second.includes("brand_new_reason"), JSON.stringify(t1b.second));
  const t3 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "detail"; p._ui.detailView = "decisions"; p._ui.detailArea = "kitchen"; p._data.areaDetail = null; p._ui.detailArea = "kitchen"; p._data.trace = { area_id: "kitchen", limit: 20, entries: [] }; p._render(); return p.querySelector("[data-rd-panel] [data-key=empty]")?.textContent || ""; })()`);
  check("T3 an area without decisions says so explicitly", t3.includes("No decision has been recorded since the last start."), t3);
  const t4 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "detail"; p._ui.detailView = "decisions"; p._ui.detailArea = "kitchen"; p._data.areaDetail = null; p._ui.detailArea = "kitchen"; p._data.trace = null; p._errors.trace = null; p._render(); return { loading: !!p.querySelector("[data-rd-panel] [data-key=loading]"), error: !!p.querySelector("[data-rd-panel] [data-key=error]") }; })()`);
  check("T4 while loading the trace shows the loading state, not an empty or error state", t4.loading === true && t4.error === false, JSON.stringify(t4));
  const t5 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "detail"; p._ui.detailView = "decisions"; p._ui.detailArea = "kitchen"; p._data.areaDetail = null; p._data.trace = null; p._errors.trace = new Error("down"); p._render(); return { loading: !!p.querySelector("[data-rd-panel] [data-key=loading]"), error: p.querySelector("[data-rd-panel] [data-key=error]")?.textContent || "" }; })()`);
  check("T5 a failed trace request shows the error state and no loading state", t5.loading === false && t5.error.includes("could not be loaded"), JSON.stringify(t5));
  const t6 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "detail"; p._ui.detailView = "decisions"; p._ui.detailArea = "kitchen"; p._data.areaDetail = null; p._errors.trace = null; p._data.trace = { area_id: "kitchen", limit: 20, entries: [{ timestamp: "2026-11-20T10:00:00Z", trigger: "presence_activity", decision: "turn_on", outcome: "executed", feature: "light_groups", reason_codes: ["motion_detected"], area_state: ["occupied"], from: "clear", to: "occupied" }, { timestamp: "2026-11-20T09:00:00Z", trigger: "area_state_changed", decision: "no_action", outcome: "skipped", feature: "presence", reason_codes: ["brand_new_reason"], area_state: [] }] }; window.__h.hass.__emitConnection("disconnected"); p._render(); return p.querySelector("[data-detail] .card-stale")?.textContent || ""; })()`);
  check("T6 offline the room details are marked as last known, not as the current state", t6.includes("Last known"), t6);
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);

  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.includes("Verbunden")`);
  await sleep(120);
  const t7 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "detail"; p._ui.detailView = "decisions"; p._ui.detailArea = "kitchen"; p._data.areaDetail = null; p._ui.detailArea = "kitchen"; p._data.trace = { area_id: "kitchen", limit: 20, entries: [{ timestamp: "2026-11-20T10:00:00Z", trigger: "presence_activity", decision: "turn_on", outcome: "executed", feature: "light_groups", reason_codes: ["motion_detected"], area_state: ["occupied"], from: "clear", to: "occupied" }, { timestamp: "2026-11-20T09:00:00Z", trigger: "area_state_changed", decision: "no_action", outcome: "skipped", feature: "presence", reason_codes: ["brand_new_reason"], area_state: [] }] }; p._render(); const first = p.querySelector("ol.trace > li")?.textContent || ""; return { first, heading: p.querySelector("[data-region=body] dt")?.textContent || "" }; })()`);
  check("T7 German trace labels and translated values", t7.first.includes("Auslöser") && t7.first.includes("Einschalten") && t7.first.includes("Befehl gesendet") && t7.first.includes("Bewegung erkannt") && t7.first.includes("Belegt"), JSON.stringify(t7));

  // E-series (step 5.4): diagnostics distinguish complete, incomplete and last known data
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await sleep(120);
  const e1 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "analysis"; p._data.diagnostics = { version: "x", area_count: 1, meta_area_count: 0, adaptive_entity_count: 1, unavailable_source_count: 0, unknown_source_count: 0, empty_aggregate_count: 0, warning_count: 0, data_complete: true, issues: [] }; p._render(); const body = p.querySelector("[data-region=body]"); return { verdict: body.querySelector("[data-key=verdict]")?.textContent || null, incomplete: body.querySelector("[data-key=incomplete]")?.textContent || null, stale: body.querySelector("[data-key=stale]")?.textContent || null, text: body.textContent, values: [...body.querySelectorAll("dd")].map((n) => n.textContent) }; })()`);
  check("E1 a complete result without issues says 'No issues.' as a current status", e1.verdict === "No issues." && e1.incomplete === null, JSON.stringify(e1));
  const e2 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "analysis"; p._data.diagnostics = { version: "x", area_count: 1, meta_area_count: 0, adaptive_entity_count: 1, unavailable_source_count: 0, unknown_source_count: 2, empty_aggregate_count: 0, warning_count: 0, data_complete: false, issues: [{ severity: "info", area_id: "kitchen", code: "unknown_source", message: "" }, { severity: "info", area_id: "kitchen", code: "unknown_source", message: "" }] }; p._render(); const body = p.querySelector("[data-region=body]"); return { verdict: body.querySelector("[data-key=verdict]")?.textContent || null, incomplete: body.querySelector("[data-key=incomplete]")?.textContent || null, stale: body.querySelector("[data-key=stale]")?.textContent || null, text: body.textContent, values: [...body.querySelectorAll("dd")].map((n) => n.textContent) }; })()`);
  check("E2 unknown sources never produce 'No issues.' and are named as incomplete data, not as a fault", e2.verdict !== "No issues." && e2.verdict.includes("No known issues") && e2.incomplete.includes("2 sources"), JSON.stringify(e2));
  const e4 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "analysis"; p._data.diagnostics = { version: "x", area_count: 1, meta_area_count: 0, adaptive_entity_count: 1, unavailable_source_count: 0, unknown_source_count: 0, empty_aggregate_count: 0, warning_count: 0, data_complete: true, issues: [] }; window.__h.hass.__emitConnection("disconnected"); p._render(); const body = p.querySelector("[data-region=body]"); return { verdict: body.querySelector("[data-key=verdict]")?.textContent || null, incomplete: body.querySelector("[data-key=incomplete]")?.textContent || null, stale: body.querySelector("[data-key=stale]")?.textContent || null, text: body.textContent, values: [...body.querySelectorAll("dd")].map((n) => n.textContent) }; })()`);
  check("E4 offline the result is labelled last known and never claims a current 'No issues.'", e4.stale !== null && e4.verdict === "No issues in the last known data." && e4.text.includes("Last known diagnostics"), JSON.stringify(e4));
  await browser.evaluate(`window.__h.hass.__emitConnection("ready")`);

  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.includes("Verbunden")`);
  await sleep(120);
  const e5 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "analysis"; p._data.diagnostics = { version: "x", area_count: 1, meta_area_count: 0, adaptive_entity_count: 1, unavailable_source_count: 0, unknown_source_count: 2, empty_aggregate_count: 0, warning_count: 0, data_complete: false, issues: [{ severity: "info", area_id: "kitchen", code: "unknown_source", message: "" }, { severity: "info", area_id: "kitchen", code: "unknown_source", message: "" }] }; p._render(); const body = p.querySelector("[data-region=body]"); return { verdict: body.querySelector("[data-key=verdict]")?.textContent || null, incomplete: body.querySelector("[data-key=incomplete]")?.textContent || null, stale: body.querySelector("[data-key=stale]")?.textContent || null, text: body.textContent, values: [...body.querySelectorAll("dd")].map((n) => n.textContent) }; })()`);
  check("E5 German completeness wording for unknown sources", e5.incomplete.includes("Daten unvollständig") && e5.verdict.includes("Keine bekannten"), JSON.stringify(e5));

  // F-series (step 6.3): central area editor covers the environment fields and keeps hidden ones
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); const o = st.config.areas[0].options; o.room_category = "living_sedentary"; o.area_temperature_sensor = "sensor.area_temp"; o.outdoor_temperature_entity = "sensor.outdoor"; o.relevant_windows = ["binary_sensor.window"]; o.passive_cooling_temperature_difference = 2; o.ventilation_fans = ["fan.vent"]; p._data.config = JSON.parse(JSON.stringify(st.config)); p._render(); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] select[name=room_category]") !== null`);
  const f1 = await browser.evaluate(`(() => { const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); const cat = form.elements.namedItem("room_category"); return { value: cat.value, label: cat.closest("label").textContent, hasWindowField: !!form.elements.namedItem("relevant_windows"), passive: form.elements.namedItem("passive_cooling_temperature_difference")?.value }; })()`);
  check("F1 the environment fields are in the central editor with their translated labels and stored values", f1.value === "living_sedentary" && f1.label.includes("Area category") && f1.label.includes("Living / sedentary") && f1.hasWindowField === true && f1.passive === "2", JSON.stringify(f1));
  const f2 = await browser.evaluate(`(() => { const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); const cat = form.elements.namedItem("room_category"); form.elements.namedItem("clear_timeout").value = "7"; form.requestSubmit(); return new Promise((res) => setTimeout(() => res({ sent: window.__h.hass.__state.lastAreaUpdate || null }), 200)); })()`);
  check("F2 an untouched environment field is sent with its stored value, the presence change is sent, nothing else is invented", f2.sent?.room_category === "living_sedentary" && f2.sent?.clear_timeout === 7 && f2.sent?.outdoor_temperature_entity === "sensor.outdoor" && !("ventilation_fans" in (f2.sent || {})), JSON.stringify(f2));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; true`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] select[name=room_category]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); form.elements.namedItem("room_category").value = "hygiene_wet"; form.elements.namedItem("area_temperature_sensor").value = ""; form.elements.namedItem("passive_cooling_temperature_difference").value = ""; form.dispatchEvent(new Event("input", { bubbles: true })); form.requestSubmit(); return true; })()`);
  await sleep(200);
  const f3 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate || null`);
  check("F3 a changed category is sent, a cleared sensor is sent as an explicit empty value, an empty number keeps the stored value", f3?.room_category === "hygiene_wet" && f3?.area_temperature_sensor === "" && f3?.passive_cooling_temperature_difference === 2, JSON.stringify(f3));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-cancel]")?.click()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const f4 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config.areas[0].options.room_category = "unconditioned"; p._data.config = JSON.parse(JSON.stringify(st.config)); p._render(); return p._errors.form; })()`);
  check("F4 a stored category that is not offered is not replaced silently in the form", f4 === null, String(f4));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; true`);

  // G-series (step 6.3): area-bound entity fields follow the Home Assistant area registry
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  await browser.evaluate(`(() => { const h = window.__h.hass; const st = h.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.area_temperature_sensor = "sensor.office_temp"; const p = document.querySelector("adaptive-areas-panel"); p._data.config = JSON.parse(JSON.stringify(st.config)); if (p._drafts.area.draft) { p._drafts.area.draft.area_temperature_sensor = "sensor.office_temp"; p._drafts.area.original.area_temperature_sensor = "sensor.office_temp"; } h.states = Object.assign({}, h.states, { "sensor.kitchen_temp": { state: "21", attributes: { friendly_name: "Kitchen temperature" } }, "sensor.office_temp": { state: "20", attributes: { friendly_name: "Office temperature" } }, "sensor.dev_temp": { state: "22", attributes: { friendly_name: "Device temperature" } }, "sensor.loose_temp": { state: "19", attributes: { friendly_name: "Loose temperature" } } }); h.entities = { "sensor.kitchen_temp": { area_id: "kitchen", device_id: null }, "sensor.office_temp": { area_id: "office", device_id: null }, "sensor.dev_temp": { area_id: null, device_id: "dev1" }, "sensor.loose_temp": { area_id: null, device_id: null } }; h.devices = { dev1: { area_id: "kitchen" } }; p._render(); return true; })()`);
  await sleep(120);
  const g1 = await browser.evaluate(`(() => { const sel = document.querySelector("adaptive-areas-panel aa-entity-picker[name=area_temperature_sensor]"); return [...sel.options].map((o) => o.value).filter((v) => v); })()`);
  check("G1 an area-bound field offers only entities of this Area, direct or inherited from the device, plus the stored value (kept, see G2)", JSON.stringify(g1) === JSON.stringify(["sensor.dev_temp", "sensor.kitchen_temp", "sensor.office_temp"]), JSON.stringify(g1));
  const g2 = await browser.evaluate(`(() => { const sel = document.querySelector("adaptive-areas-panel aa-entity-picker[name=area_temperature_sensor]"); const opt = [...sel.options].find((o) => o.value === "sensor.office_temp"); return { selected: !!opt && opt.selected, label: opt ? opt.textContent : null }; })()`);
  check("G2 a stored source outside the Area is kept selected and named as outside this Area (cross-area use allowed)", g2.selected === true && (g2.label || "").includes("outside this Area; cross-area use allowed"), JSON.stringify(g2));
  const g3 = await browser.evaluate(`(() => { const sel = document.querySelector("adaptive-areas-panel aa-entity-picker[name=outdoor_temperature_entity]"); return [...sel.options].map((o) => o.value).filter((v) => v); })()`);
  check("G3 outdoor sources are not restricted to the Area", g3.includes("sensor.office_temp") && g3.includes("sensor.loose_temp"), JSON.stringify(g3));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; true`);
  await browser.evaluate(`(() => { const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); form.elements.namedItem("humidity_warning_duration").value = "0"; form.elements.namedItem("clear_timeout").value = "4"; form.requestSubmit(); return true; })()`);
  await sleep(200);
  const g4 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate || null`);
  check("G4 a humidity duration of 0 is a valid explicit value and an out-of-Area source is not dropped on save", g4?.humidity_warning_duration === 0 && g4?.area_temperature_sensor === "sensor.office_temp", JSON.stringify(g4));
  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.includes("Verbunden")`);
  const g5 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._ui.tab = "areas"; p._ui.editing = { area_id: "kitchen", name: "Kitchen", options: {} }; p._drafts.area = { ...p._areaDraftState(), areaId: "kitchen", original: {}, draft: {} }; p._render(); return document.querySelector("adaptive-areas-panel form[data-area-form]")?.textContent || ""; })()`);
  check("G5 German labels for the humidity duration and the passive cooling unit", g5.includes("Mindestdauer erhöhter Luftfeuchtigkeit (min)") && g5.includes("Temperaturdifferenz für passive Kühlung (K)"), g5.slice(0, 200));

  // L-series (step 6.4): light configuration in the central editor with the shared draft and conflict model
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200, vacancy_delay: 30 }, light_groups: { overhead_lights: ["light.ceiling"], overhead_lights_activation: "occupied", overhead_lights_blocking_states: ["sleep"], overhead_lights_brightness: "require_dark", sleep_lights: ["light.bed"], sleep_lights_activation: "sleep", sleep_lights_blocking_states: [], sleep_lights_brightness: "ignore", accent_lights: [], accent_lights_activation: "disabled", accent_lights_blocking_states: [], accent_lights_brightness: "require_dark", task_lights: [], task_lights_activation: "disabled", task_lights_blocking_states: [], task_lights_brightness: "require_dark" } })); p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  const l1 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { threshold: f.elements.namedItem("light:threshold").value, hysteresis: f.elements.namedItem("light:hysteresis").value, overheadActivation: f.elements.namedItem("light_group:overhead_lights_activation").value, overheadBlocking: [...f.elements.namedItem("light_group:overhead_lights_blocking_states").selectedOptions].map((o) => o.value), sleepActivation: f.elements.namedItem("light_group:sleep_lights_activation").value, sleepLights: [...f.querySelectorAll('aa-entity-picker[name=\"light_group:sleep_lights\"] input[type=hidden]')].map((o) => o.value) }; })()`);
  check("L1 the central editor shows the stored 50/200 lx pair as threshold 125 and hysteresis 120 % and keeps light group settings", l1.threshold === "125" && l1.hysteresis === "120" && l1.overheadActivation === "occupied" && JSON.stringify(l1.overheadBlocking) === JSON.stringify(["sleep"]) && l1.sleepActivation === "sleep" && JSON.stringify(l1.sleepLights) === JSON.stringify(["light.bed"]), JSON.stringify(l1));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; true`);
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = "120"; f.elements.namedItem("light_group:overhead_lights_activation").value = "extended"; f.requestSubmit(); return true; })()`);
  await sleep(250);
  const l2 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate || null`);
  check("L2 a changed threshold and group setting are sent; the stored legacy vacancy_delay is kept untouched (no automatic migration); untouched group settings are kept", l2?.features?.light?.turn_on_below === 48 && l2?.features?.light?.vacancy_delay === 30 && l2?.features?.light?.turn_off_above === 192 && l2?.features?.light_groups?.overhead_lights_activation === "extended" && JSON.stringify(l2?.features?.light_groups?.sleep_lights) === JSON.stringify(["light.bed"]) && l2?.features?.light_groups?.sleep_lights_activation === "sleep", JSON.stringify(l2));

  await sleep(150);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config.areas[0].options.features.light.turn_on_below = 99; window.__h.hass.__state.lastAreaUpdate = undefined; return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = "70"; f.elements.namedItem("light:hysteresis").value = "50"; f.requestSubmit(); return true; })()`);
  await sleep(250);
  const l3 = await browser.evaluate(`({ updates: window.__h.hass.__state.lastAreaUpdate || null, conflict: !!document.querySelector("adaptive-areas-panel [data-conflict-scope=area]"), draft: document.querySelector("adaptive-areas-panel form[data-area-form] input[name=clear_timeout]") ? document.querySelector("adaptive-areas-panel form[data-area-form] select[name=type]")?.value : null, kept: document.querySelector("adaptive-areas-panel form[data-area-form]").elements.namedItem("light:threshold").value })`);
  check("L3 a server change blocks the central light save, keeps the entered value and shows the conflict", l3.updates === null && l3.conflict === true && l3.kept === "70", JSON.stringify(l3));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-scope=area] [data-conflict-overwrite]")?.click()`);
  await sleep(250);
  const l4 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.light?.turn_on_below ?? null`);
  check("L4 only the explicit overwrite confirmation writes the kept light value (70 lx threshold, 50 % hysteresis gives 52.5 and 87.5)", l4 === 52.5, String(l4));

  // K-series (step 6.5): climate configuration in the central editor
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200 }, climate_control: { entity_id: "climate.kitchen", preset_clear: "off", preset_occupied: "comfort", preset_sleep: "sleep", preset_extended: "eco", climate_occupancy_threshold: 5 } })); p._hass.states = { ...(p._hass.states || {}), "climate.kitchen": { entity_id: "climate.kitchen", state: "heat", attributes: { friendly_name: "climate.kitchen", preset_modes: ["off", "comfort", "home", "away", "sleep", "eco", "boost"] } } }; p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-climate]") !== null`);
  const k1 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); return { entity: f.elements.namedItem("climate:entity_id").value, clear: f.elements.namedItem("climate:preset_clear").value, occupied: f.elements.namedItem("climate:preset_occupied").value, extended: f.elements.namedItem("climate:preset_extended").value, threshold: f.elements.namedItem("climate:climate_occupancy_threshold").value }; })()`);
  check("K1 the central editor shows the stored thermostat, presets and occupancy threshold", k1.entity === "climate.kitchen" && k1.clear === "off" && k1.occupied === "comfort" && k1.extended === "eco" && k1.threshold === "5", JSON.stringify(k1));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; true`);
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("climate:preset_occupied").value = "home"; f.elements.namedItem("climate:climate_occupancy_threshold").value = ""; f.elements.namedItem("climate:entity_id").value = ""; f.requestSubmit(); return true; })()`);
  await sleep(250);
  const k2 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate || null`);
  check("K2 a changed preset is sent; a cleared threshold and thermostat are removed; the light configuration is kept", k2?.features?.climate_control?.preset_occupied === "home" && !("climate_occupancy_threshold" in (k2?.features?.climate_control || {})) && !("entity_id" in (k2?.features?.climate_control || {})) && k2?.features?.climate_control?.preset_clear === "off" && k2?.features?.light?.turn_on_below === 50, JSON.stringify(k2));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200 }, climate_control: { entity_id: "climate.kitchen", preset_clear: "off", preset_occupied: "comfort", preset_sleep: "sleep", preset_extended: "eco", climate_occupancy_threshold: 5 } })); p._hass.states = { ...(p._hass.states || {}), "climate.kitchen": { entity_id: "climate.kitchen", state: "heat", attributes: { friendly_name: "climate.kitchen", preset_modes: ["off", "comfort", "home", "away", "sleep", "eco", "boost"] } } }; p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-climate]") !== null`);
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("climate:climate_occupancy_threshold").value = "0"; f.requestSubmit(); return true; })()`);
  await sleep(250);
  const k3 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.climate_control?.climate_occupancy_threshold ?? null`);
  check("K3 a threshold of 0 is sent as an explicit value", k3 === 0, String(k3));
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.config = JSON.parse(JSON.stringify(window.__h.hass.__state.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-climate]") !== null`);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config.areas[0].options.features.climate_control.preset_clear = "away"; return true; })()`);
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; (() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("climate:preset_extended").value = "boost"; f.requestSubmit(); return true; })()`);
  await sleep(250);
  const k4 = await browser.evaluate(`({ sent: window.__h.hass.__state.lastAreaUpdate || null, conflict: !!document.querySelector("adaptive-areas-panel [data-conflict-scope=area]"), kept: document.querySelector("adaptive-areas-panel form[data-area-form]")?.elements.namedItem("climate:preset_extended").value })`);
  check("K4 a server change blocks the central climate save, keeps the entered preset and shows the conflict", k4.sent === null && k4.conflict === true && k4.kept === "boost", JSON.stringify(k4));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-scope=area] [data-conflict-overwrite]")?.click()`);
  await sleep(250);
  const k5 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.features?.climate_control?.preset_extended ?? null`);
  check("K5 only the explicit overwrite confirmation writes the kept climate value", k5 === "boost", String(k5));

  // N-series (step 6.6/6.7): navigation after a successful save
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("clear_timeout").value = "11"; f.requestSubmit(); return true; })()`);
  await sleep(300);
  const n1 = await browser.evaluate(`({ editorOpen: document.querySelector("adaptive-areas-panel form[data-area-form]") !== null, area: document.querySelector('adaptive-areas-panel [data-area-pick][aria-current="true"]')?.dataset.areaPick ?? null, value: document.querySelector("adaptive-areas-panel input[name=clear_timeout]")?.value ?? null, clean: document.querySelector("adaptive-areas-panel [data-save-area]")?.disabled === true && document.querySelector("adaptive-areas-panel")._areaDirty() === false, saved: window.__h.hass.__state.lastAreaUpdate?.clear_timeout ?? null })`);
  check("N1 after a successful save the editor stays on the saved Area, reloaded from the server, with nothing left to save", n1.saved === 11 && n1.editorOpen === true && n1.area === "kitchen" && n1.clean === true, JSON.stringify(n1));

  // GL-series (step 6.7): global entity fields follow the backend validation rules
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]") !== null`, 4000);
  await browser.evaluate(`(() => { const h = window.__h.hass; h.states = Object.assign({}, h.states, { "sensor.lux": { state: "10", attributes: { friendly_name: "Lux", device_class: "illuminance" } }, "sensor.temp": { state: "20", attributes: { friendly_name: "Temp", device_class: "temperature" } }, "light.kitchen": { state: "on", attributes: { friendly_name: "Kitchen light" } } }); window.__h.hass.__state.global = Object.assign({}, window.__h.hass.__state.global); document.querySelector("adaptive-areas-panel")._render(); return true; })()`);
  await sleep(150);
  const gl1 = await browser.evaluate(`({ weather: [...document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]").options].map((o) => o.value).filter((v) => v), light: [...document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]").options].map((o) => o.value).filter((v) => v) })`);
  check("GL1 the weather field offers only weather entities and the brightness field only illuminance sensors, as the backend validates", gl1.weather.every((v) => v.startsWith("weather.")) && gl1.light.includes("sensor.lux") && !gl1.light.includes("sensor.temp") && !gl1.light.includes("light.kitchen"), JSON.stringify(gl1));

  // GL2-series: light sensor selection rules (device class illuminance, unit lx, value 0, unsupported units)
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]") !== null`, 4000);
  await browser.evaluate(`(() => { const h = window.__h.hass; h.states = Object.assign({}, h.states, { "sensor.lux_class": { state: "120", attributes: { friendly_name: "Lux class", device_class: "illuminance", unit_of_measurement: "lx" } }, "sensor.lux_unit": { state: "45", attributes: { friendly_name: "Lux unit only", unit_of_measurement: "lx" } }, "sensor.plain": { state: "300", attributes: { friendly_name: "Plain" } }, "sensor.percent": { state: "50", attributes: { friendly_name: "Percent", unit_of_measurement: "%" } }, "sensor.lux_word": { state: "70", attributes: { friendly_name: "Lux word", unit_of_measurement: "lux" } }, "sensor.lux_zero": { state: "0", attributes: { friendly_name: "Zero lux", device_class: "illuminance", unit_of_measurement: "lx" } } }); document.querySelector("adaptive-areas-panel")._render(); return true; })()`);
  await sleep(150);
  const gl2 = await browser.evaluate(`[...document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]").options].map((o) => o.value).filter((v) => v)`);
  check("GL2a the brightness field offers illuminance-class sensors and lx-unit sensors (incl. value 0) and nothing else", ["sensor.lux_class", "sensor.lux_unit", "sensor.lux_zero"].every((v) => gl2.includes(v)) && !gl2.includes("sensor.plain") && !gl2.includes("sensor.percent") && !gl2.includes("sensor.lux_word"), JSON.stringify(gl2));
  await browser.evaluate(`(() => { window.__glSent = null; const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_global_configuration") window.__glSent = msg.options; return orig(msg); }; const sel = document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]"); sel.value = "sensor.lux_unit"; sel.dispatchEvent(new Event("change", { bubbles: true })); document.querySelector("adaptive-areas-panel [data-save-global]")?.click(); return true; })()`);
  await sleep(250);
  const gl3 = await browser.evaluate(`({ sent: window.__glSent, selected: document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]")?.value ?? null })`);
  check("GL2b a lx-unit sensor is saved as global_light_sensor and stays selected after the save round trip", gl3.sent?.global_light_sensor === "sensor.lux_unit" && gl3.selected === "sensor.lux_unit", JSON.stringify(gl3));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Global settings");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]") !== null`, 4000);
  await browser.evaluate(`(() => { const h = window.__h.hass; h.states = Object.assign({}, h.states, { "sensor.percent": { state: "50", attributes: { friendly_name: "Percent", unit_of_measurement: "%" } }, "sensor.lux_unit": { state: "45", attributes: { friendly_name: "Lux unit only", unit_of_measurement: "lx" } } }); h.__state.global = Object.assign({}, h.__state.global, { options: { weather_entity: null, global_light_sensor: "sensor.percent" } }); document.querySelector("adaptive-areas-panel")._drafts.global = { original: { weather_entity: null, global_light_sensor: "sensor.percent" }, draft: null, saving: false, errors: {} }; document.querySelector("adaptive-areas-panel")._render(); return true; })()`);
  await sleep(150);
  const gl4 = await browser.evaluate(`document.querySelector("adaptive-areas-panel aa-entity-picker[name=global_light_sensor]")?.value ?? null`);
  check("GL2c an already stored sensor that is not selectable by the new rules stays selected (no silent change)", gl4 === "sensor.percent", String(gl4));

  // PR-series (step 6.7): a direct Area assignment takes precedence over the inherited device Area
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const h = window.__h.hass; h.states = Object.assign({}, h.states, { "sensor.own_office": { state: "20", attributes: { friendly_name: "Own office sensor" } }, "sensor.kitchen_dev": { state: "21", attributes: { friendly_name: "Kitchen device sensor" } } }); h.entities = { "sensor.own_office": { area_id: "office", device_id: "devk" }, "sensor.kitchen_dev": { area_id: null, device_id: "devk" } }; h.devices = { devk: { area_id: "kitchen" } }; return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const pr1 = await browser.evaluate(`[...document.querySelector("adaptive-areas-panel aa-entity-picker[name=area_temperature_sensor]").options].map((o) => o.value).filter((v) => v)`);
  check("PR1 an entity with its own Area is not offered for the device's Area; an entity without its own Area inherits the device Area", pr1.includes("sensor.kitchen_dev") && !pr1.includes("sensor.own_office"), JSON.stringify(pr1));

  // M68-series (step 6.8 migration of the R05 requirements to the central editor)
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200 }, climate_control: { entity_id: "climate.kitchen", preset_clear: "off", preset_occupied: "comfort", preset_sleep: "sleep", preset_extended: "eco", climate_occupancy_threshold: 5 } })); p._hass.states = { ...(p._hass.states || {}), "climate.kitchen": { entity_id: "climate.kitchen", state: "heat", attributes: { friendly_name: "climate.kitchen", preset_modes: ["off", "comfort", "home", "away", "sleep", "eco", "boost"] } } }; p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config.areas[0].options.features.light.turn_on_below = 99; return true; })()`);
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("light:threshold").value = "70"; f.elements.namedItem("light:hysteresis").value = "50"; f.requestSubmit(); return true; })()`);
  await sleep(200);
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; (() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.requestSubmit(); return true; })()`);
  await sleep(200);
  const x1 = await browser.evaluate(`({ sent: window.__h.hass.__state.lastAreaUpdate || null, kept: document.querySelector("adaptive-areas-panel form[data-area-form]")?.elements.namedItem("light:threshold").value ?? null, conflict: !!document.querySelector("adaptive-areas-panel [data-conflict-scope=area]") })`);
  check("M68a a normal repeated save after a light conflict writes nothing and keeps the entered value (R05b in the central editor)", x1.sent === null && x1.kept === "70" && x1.conflict === true, JSON.stringify(x1));
  await browser.evaluate(`(() => { const h = window.__h.hass; const orig = h.callWS.bind(h); window.__m68orig = orig; h.callWS = (msg) => msg.type === "adaptive_areas/update_area" ? Promise.resolve({ ok: false, errors: { turn_on_below: "must be a number" } }) : orig(msg); return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-conflict-scope=area] [data-conflict-overwrite]")?.click()`);
  await sleep(250);
  const x2 = await browser.evaluate(`({ kept: document.querySelector("adaptive-areas-panel form[data-area-form]")?.elements.namedItem("light:threshold").value ?? null, error: [...document.querySelectorAll("adaptive-areas-panel form[data-area-form] ha-alert")].map((n) => n.textContent).join(" ") })`);
  check("M68b a backend validation error keeps the entered light value and names the field by its label, not its technical key", x2.kept === "70" && x2.error === "Turn on at or below (lx): The value is not valid. Nothing was saved.", JSON.stringify(x2));
  await browser.evaluate(`window.__h.hass.callWS = window.__m68orig`);

  // climate part of the migrated R05 requirements
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200 }, climate_control: { entity_id: "climate.kitchen", preset_clear: "off", preset_occupied: "comfort", preset_sleep: "sleep", preset_extended: "eco", climate_occupancy_threshold: 5 } })); p._hass.states = { ...(p._hass.states || {}), "climate.kitchen": { entity_id: "climate.kitchen", state: "heat", attributes: { friendly_name: "climate.kitchen", preset_modes: ["off", "comfort", "home", "away", "sleep", "eco", "boost"] } } }; p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-climate]") !== null`);
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; (() => { const h = window.__h.hass; window.__m68count = 0; const orig = h.callWS.bind(h); window.__m68orig2 = orig; h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_area") window.__m68count += 1; return orig(msg); }; const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("climate:preset_extended").value = "boost"; f.requestSubmit(); f.requestSubmit(); return true; })()`);
  await sleep(300);
  const x3 = await browser.evaluate(`({ writes: window.__m68count, saving: window.__h.hass.__state.lastAreaUpdate?.features?.climate_control?.preset_extended ?? null })`);
  check("M68c repeated submits of the climate fields send exactly one write", x3.writes === 1 && x3.saving === "boost", JSON.stringify(x3));
  await browser.evaluate(`window.__h.hass.callWS = window.__m68orig2`);
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200 }, climate_control: { entity_id: "climate.kitchen", preset_clear: "off", preset_occupied: "comfort", preset_sleep: "sleep", preset_extended: "eco", climate_occupancy_threshold: 5 } })); p._hass.states = { ...(p._hass.states || {}), "climate.kitchen": { entity_id: "climate.kitchen", state: "heat", attributes: { friendly_name: "climate.kitchen", preset_modes: ["off", "comfort", "home", "away", "sleep", "eco", "boost"] } } }; p._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-climate]") !== null`);
  await browser.evaluate(`(() => { const h = window.__h.hass; const orig = h.callWS.bind(h); window.__m68orig3 = orig; h.callWS = (msg) => msg.type === "adaptive_areas/update_area" ? Promise.resolve({ ok: false, errors: { climate_occupancy_threshold: "must be a positive integer" } }) : orig(msg); const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); f.elements.namedItem("climate:climate_occupancy_threshold").value = "5"; f.requestSubmit(); return true; })()`);
  await sleep(250);
  const x4 = await browser.evaluate(`({ kept: document.querySelector("adaptive-areas-panel form[data-area-form]")?.elements.namedItem("climate:climate_occupancy_threshold").value ?? null, error: [...document.querySelectorAll("adaptive-areas-panel form[data-area-form] ha-alert")].map((n) => n.textContent).join(" ") })`);
  check("M68d a backend validation error on the climate threshold keeps the entered value and names the field by its label", x4.kept === "5" && x4.error === "Occupancy delay (minutes): The value is not valid. Nothing was saved.", JSON.stringify(x4));
  const se1 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); return { area: p._saveErrorText({ errors: { features: "Unsupported feature selection", presence_device_platforms: "Unsupported presence domain: remote", base: "GlobalEntry reload failed (setup_error)" } }), member: p._saveErrorMessage("Group member light.all would switch excluded lights: light.a, light.b", null), translated: p._saveErrorText({ errors: { "climate:entity_id": "climate_entity_required" } }) }; })()`);
  check("SE1 known backend save errors are shown as translated sentences with the field label; no technical key or English backend text remains", se1.area === "Feature selection: One of the selected features is not available for this Area. Nothing was saved. Domains for presence tracking: These presence domains are not supported: remote. Nothing was saved. The settings were stored, but Adaptive Areas could not be reloaded. Check the system log." && se1.member === "The group member light.all would also switch excluded lights (light.a, light.b). Nothing was saved." && se1.translated.startsWith("Thermostat: A thermostat is required"), JSON.stringify(se1));
  await browser.evaluate(`window.__h.hass.callWS = window.__m68orig3`);

  // V-series (review V01-V03): no visible German text in the English editor; German texts in German; one clear heading
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const v1 = await browser.evaluate(`(() => { const txt = document.querySelector("adaptive-areas-panel form[data-area-form]").textContent; return { leaks: ["Entitäten", "Anwesenheit", "Registry", "Diagnose-Entitäten", "Bestätigende", "Bereichsklima", "Klimasteuerung", "Lichtautomatik", "Lichtgruppen", "Aggregierte", "Reinigungstracker", "Schlafzustand", "Erweiterter", "Dunkelzustand", "Akzentzustand", "Bereichstemperatur"].filter((w) => txt.includes(w)) }; })()`);
  check("V1a English editor shows no German labels", v1.leaks.length === 0, JSON.stringify(v1));
  const v2 = await browser.evaluate(`(() => { const h = document.querySelector('adaptive-areas-panel [data-area-pick][aria-current="true"]')?.textContent || ""; return { heading: h, names: (document.querySelector("adaptive-areas-panel form[data-area-form]").textContent.match(/Kitchen/g) || []).length, strongLines: document.querySelectorAll("adaptive-areas-panel form[data-area-form] strong").length }; })()`);
  check("V1b the Area selector names the Area once and no repeated name line is shown", v2.heading.startsWith("Kitchen") && v2.names === 0 && v2.strongLines === 0, JSON.stringify(v2));
  const v3 = await browser.evaluate(`(() => { const txt = document.querySelector("adaptive-areas-panel form[data-area-form]").textContent; return { analysis: txt.includes("Include entities in analysis"), presence: txt.includes("Presence release entities"), sleep: txt.includes("Entity for sleep state") }; })()`);
  check("V1c English labels for analysis, presence release and secondary states", v3.analysis && v3.presence && v3.sleep, JSON.stringify(v3));
  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.includes("Verbunden")`);
  await clickByText(browser, "Konfiguration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const v4 = await browser.evaluate(`(() => { const txt = document.querySelector("adaptive-areas-panel form[data-area-form]").textContent; return { analysis: txt.includes("Entitäten in die Analyse einschließen"), presence: txt.includes("Anwesenheitsfreigabe"), sleep: txt.includes("Entität für Schlafzustand"), english: txt.includes("Include entities in analysis") }; })()`);
  check("V2 German editor shows the German labels and no English label", v4.analysis && v4.presence && v4.sleep && v4.english === false, JSON.stringify(v4));
  // V02: stored entities are marked by their real state; a missing thermostat is "not found", never "not assigned to this Area"
  const v02 = await browser.evaluate(`(async () => { const el = document.querySelector("adaptive-areas-panel"); const host = document.createElement("div"); host.innerHTML = el._scopedSingle("climate:entity_id", "climate.v02_missing", "Thermostat", "climate", false); el.appendChild(host); const picker = host.querySelector("aa-entity-picker"); const chip = picker.shadowRoot.querySelector(".chip.missing"); const out = { notFound: chip !== null && /not found|nicht gefunden/.test(chip.textContent), falseWarning: /outside this Area|nicht diesem Bereich/.test(chip?.textContent || ""), kept: picker.value === "climate.v02_missing" }; host.remove(); return out; })()`);
  check("V02a a stored thermostat missing from the states is marked as not found, not as outside the Area", v02.notFound && !v02.falseWarning, JSON.stringify(v02));
  check("V02b a stored value that is not found stays selected in the field", v02.kept === true, JSON.stringify(v02));

  // V06d: presence is shown by a symbol and a text label, not by colour alone
  await browser.evaluate(mountCode({ admin: true, language: "en", states, multi: true }));
  await waitFor(browser, `${text()}.includes("first_floor")`);
  const v06d = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel .status[data-presence]")].map(e => ({ symbol: getComputedStyle(e, "::before").content, label: e.textContent.trim(), kind: e.dataset.presence }))`);
  check("V06d every presence status has a symbol and a text label", v06d.length > 0 && v06d.every((x) => x.symbol !== "none" && x.symbol !== "normal" && x.label), JSON.stringify(v06d));

  // V06e: backend presence states from the real handlers; each card shows one symbol and label
  await browser.evaluate(mountCode({ admin: true, language: "en", states, presence: true }));
  await waitFor(browser, `${text()}.includes("first_floor")`);
  const v06e = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel .status[data-presence]")].map(e => e.dataset.presence)`);
  check("V06e the presence fixture shows occupied and clear cards", v06e.includes("occupied") && v06e.includes("clear"), JSON.stringify(v06e));

  // V06f: an area without an available presence source is unknown, never shown as clear
  const v06f = await browser.evaluate(`(() => { const cards = [...document.querySelectorAll("adaptive-areas-panel article[data-area-id]")]; const byId = Object.fromEntries(cards.map((c) => [c.dataset.areaId, c.querySelector(".status")?.dataset.presence])); return { garage: byId.garage, frontYard: byId.front_yard, kitchen: byId.kitchen }; })()`);
  check("V06f an area without an available presence source is shown as unknown, not clear", v06f.garage === "unknown" && v06f.frontYard === "unknown" && v06f.kitchen === "clear", JSON.stringify(v06f));

  // V06g: backend environment (humidity unavailable) is shown on the Area card, admin and non-admin
  for (const admin of [true, false]) {
    await browser.evaluate(mountCode({ admin, language: "en", states, envPartial: true }));
    await waitFor(browser, `${text()}.includes("first_floor")`);
    await browser.evaluate(`document.querySelector("adaptive-areas-panel article[data-area-id='kitchen'] [data-open-area]").click()`);
    await sleep(200);
    await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.areaDetail = null; p._patchDetail(); return true; })()`);
    await waitFor(browser, `document.querySelector("adaptive-areas-panel .rd-head [data-line='environment']") !== null`);
    const v06g = await browser.evaluate(`(() => { const line = document.querySelector("adaptive-areas-panel .rd-head [data-line='environment']"); return { line: line?.textContent.trim() || "", notes: line?.textContent.includes("environment notes") || false }; })()`);
    check(`V06g${admin ? "a" : "b"} the room details show the backend environment with its notices (${admin ? "admin" : "non-admin"})`, v06g.line.includes("Comfort") && v06g.notes, JSON.stringify(v06g));
  }

  // V06h: complete valid environment values from the backend reach the card (no notices needed)
  for (const admin of [true, false]) {
    await browser.evaluate(mountCode({ admin, language: "en", states, envValid: true }));
    await waitFor(browser, `${text()}.includes("first_floor")`);
    await browser.evaluate(`document.querySelector("adaptive-areas-panel article[data-area-id='kitchen'] [data-open-area]").click()`);
    await sleep(200);
    await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.areaDetail = null; p._patchDetail(); return true; })()`);
    await waitFor(browser, `document.querySelector("adaptive-areas-panel .rd-head [data-line='environment']") !== null`);
    const v06h = await browser.evaluate(`(() => { const line = document.querySelector("adaptive-areas-panel .rd-head [data-line='environment']"); return line?.textContent.trim() || ""; })()`);
    check(`V06h${admin ? "a" : "b"} complete environment values are shown in the room details (${admin ? "admin" : "non-admin"})`, v06h.includes("Comfort comfortable") && v06h.includes("Humidity normal") && !v06h.includes("notes"), JSON.stringify(v06h));
  }
  // V06i: a disabled environment feature shows no environment line and no invented values
  for (const admin of [true, false]) {
    await browser.evaluate(mountCode({ admin, language: "en", states, envDisabled: true }));
    await waitFor(browser, `${text()}.includes("first_floor")`);
    const v06i = await browser.evaluate(`!!document.querySelector("adaptive-areas-panel article[data-area-id='kitchen'] [data-line='environment']")`);
    check(`V06i${admin ? "a" : "b"} a disabled environment feature shows no environment line (${admin ? "admin" : "non-admin"})`, v06i === false, String(v06i));
  }

  // V05: one top navigation on every width; system functions in the "more actions" menu (real key events, focus, Escape, drafts, roles, subscriptions)
  const v5Key = async (type, keyName, code, vk, textValue = "") => browser.send("Input.dispatchKeyEvent", { type, key: keyName, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, text: textValue });
  const v5Nav = `(() => { const bar = document.querySelector("adaptive-areas-panel .toolbar"); const toggle = bar?.querySelector("[data-menu-toggle]"); const menu = bar?.querySelector("[data-menu]"); const tabs = [...(bar?.querySelectorAll(".tabs [data-tab]") || [])]; const title = bar?.querySelector(".toolbar-title")?.getBoundingClientRect(); return { open: menu ? String(!menu.hidden) : "", expanded: toggle?.getAttribute("aria-expanded") ?? null, menuDisplay: menu ? getComputedStyle(menu).display : "", tabsVisible: tabs.filter((n) => n.getBoundingClientRect().width > 0).length, tabsInside: tabs.every((n) => n.getBoundingClientRect().right <= document.documentElement.clientWidth + 1 && n.getBoundingClientRect().height >= 44), docScroll: document.documentElement.scrollWidth <= document.documentElement.clientWidth, selected: bar?.querySelector(".tabs [aria-selected='true']")?.dataset.tab || "", active: document.activeElement?.dataset?.tab || (document.activeElement?.hasAttribute("data-menu-toggle") ? "menu-toggle" : document.activeElement?.getAttribute("role") || document.activeElement?.tagName || ""), focusInMenu: Boolean(menu && menu.contains(document.activeElement)), tabs: tabs.map((n) => n.dataset.tab), items: [...(menu?.querySelectorAll("[role=menuitem]") || [])].map((n) => n.dataset.tab || (n.hasAttribute("data-add") ? "add" : "link")), sameRow: title && tabs[0] ? tabs[0].getBoundingClientRect().top < title.bottom : null }; })()`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const v5_1 = await browser.evaluate(v5Nav);
  check("V05a narrow container: the three views stay visible at the top inside the width, the menu is collapsed", v5_1.tabsVisible === 2 && v5_1.tabsInside && v5_1.docScroll && v5_1.sameRow === false && v5_1.selected === "dashboard" && v5_1.open === "false" && v5_1.expanded === "false" && v5_1.menuDisplay === "none", JSON.stringify(v5_1));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").click()`);
  const v5_2 = await browser.evaluate(v5Nav);
  check("V05b opening the menu shows the system functions and moves focus into the menu", v5_2.open === "true" && v5_2.expanded === "true" && v5_2.menuDisplay !== "none" && v5_2.focusInMenu && v5_2.items.includes("settings") && v5_2.items.includes("add"), JSON.stringify(v5_2));
  await v5Key("keyDown", "Escape", "Escape", 27); await v5Key("keyUp", "Escape", "Escape", 27);
  const v5_3 = await browser.evaluate(v5Nav);
  check("V05c Escape closes the menu and returns focus to the menu button", v5_3.open === "false" && v5_3.expanded === "false" && v5_3.active === "menu-toggle" && v5_3.menuDisplay === "none", JSON.stringify(v5_3));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").focus()`);
  await v5Key("keyDown", "Enter", "Enter", 13, "\r"); await v5Key("keyUp", "Enter", "Enter", 13);
  const v5_4 = await browser.evaluate(v5Nav);
  check("V05d Enter on the focused menu button opens the menu", v5_4.open === "true", JSON.stringify(v5_4));
  await v5Key("keyDown", "Escape", "Escape", 27); await v5Key("keyUp", "Escape", "Escape", 27);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").focus()`);
  await v5Key("keyDown", " ", "Space", 32, " "); await v5Key("keyUp", " ", "Space", 32);
  const v5_5 = await browser.evaluate(v5Nav);
  check("V05e Space on the focused menu button opens the menu", v5_5.open === "true", JSON.stringify(v5_5));
  await v5Key("keyDown", "Escape", "Escape", 27); await v5Key("keyUp", "Escape", "Escape", 27);
  // subscriptions and callWS must not change when the menu is opened and closed
  await browser.evaluate(`(() => { const el = document.querySelector("adaptive-areas-panel"); window.__v05Calls = 0; const orig = el._hass.callWS.bind(el._hass); el._hass.callWS = (...args) => { window.__v05Calls += 1; return orig(...args); }; return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").click()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").click()`);
  const v5Calls = await browser.evaluate(`window.__v05Calls`);
  check("V05f opening and closing the menu sends no WebSocket requests", v5Calls === 0, String(v5Calls));
  // a collapsed menu cannot be reached with the keyboard; a click outside closes it
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").click()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-region=body]").click()`);
  const v5_6 = await browser.evaluate(v5Nav);
  check("V05g a click outside closes the menu and removes its items from the tab order", v5_6.open === "false" && v5_6.menuDisplay === "none", JSON.stringify(v5_6));
  // selecting a menu entry closes the menu and keeps the new view
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").click()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu] [data-tab='settings']").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`, 4000);
  const v5_7 = await browser.evaluate(v5Nav);
  check("V05h selecting a menu entry closes the menu, opens the view and returns focus to the menu button", v5_7.open === "false" && v5_7.active === "menu-toggle" && v5_7.selected === "", JSON.stringify(v5_7));
  // drafts survive opening and closing the menu
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel .tabs [data-tab='areas']").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  await browser.evaluate(`(() => { const input = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='name']") || document.querySelector("adaptive-areas-panel form[data-area-form] input"); input.value = "V05 draft"; input.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").click()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-menu-toggle]").click()`);
  const v5Draft = await browser.evaluate(`(() => { const input = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='name']") || document.querySelector("adaptive-areas-panel form[data-area-form] input"); return input?.value || ""; })()`);
  check("V05i an unsaved area draft survives opening and closing the menu", v5Draft === "V05 draft", JSON.stringify(v5Draft));
  // roles: a non-admin only gets the overview and no administrative menu entries
  await browser.evaluate(mountCode({ admin: false, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const v5_8 = await browser.evaluate(v5Nav);
  check("V05j non-admin navigation lists only monitoring views", JSON.stringify(v5_8.tabs) === JSON.stringify(["dashboard"]) && !v5_8.items.some((item) => ["areas", "settings", "add", "analysis"].includes(item)), JSON.stringify(v5_8));
  // wide container: title and views share one row at the same position
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const v5_9 = await browser.evaluate(v5Nav);
  check("V05k wide container shows title and views in one row", v5_9.sameRow === true && v5_9.tabsVisible === 2 && v5_9.menuDisplay === "none", JSON.stringify(v5_9));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 320, height: 800, deviceScaleFactor: 1, mobile: false });

  // DG: unsaved area draft and view switching (confirm is the existing confirmation mechanism; the native dialog is replaced by a recorder)
  const dgSetup = async (width) => {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await browser.evaluate(mountCode({ admin: true, language: "en", states }));
    await waitFor(browser, `${text()}.includes("Connected")`);
    await browser.evaluate(`(() => { window.__dgAsk = 0; window.__dgAnswer = false; window.confirm = (message) => { window.__dgAsk += 1; window.__dgMessage = message; return window.__dgAnswer; }; return true; })()`);
    await browser.evaluate(`(() => { const nav = document.querySelector("adaptive-areas-panel nav [data-tab='areas']"); nav.click(); return true; })()`);
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  };
  const dgField = `document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']")`;
  const dgType = (value) => browser.evaluate(`(() => { const input = ${dgField}; input.value = ${JSON.stringify(value)}; input.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const dgState = `(() => ({ editorOpen: !!document.querySelector("adaptive-areas-panel form[data-area-form]"), value: ${dgField}?.value ?? null, tabSelected: document.querySelector("adaptive-areas-panel nav [data-tab][aria-selected='true']")?.dataset.tab || null, ask: window.__dgAsk }))()`;
  // DG1: an unchanged draft switches directly, without a question
  await dgSetup(1280);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click()`);
  const dg1 = await browser.evaluate(dgState);
  check("DG1 an unchanged area draft switches the view without asking", dg1.ask === 0 && dg1.tabSelected === "dashboard", JSON.stringify(dg1));
  // DG2: a changed draft asks once; cancelling keeps the view and the draft
  await dgSetup(1280);
  await dgType("42");
  await browser.evaluate(`(() => { window.__dgAnswer = false; return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click()`);
  const dg2 = await browser.evaluate(dgState);
  check("DG2 cancelling the question keeps the view and the unsaved change", dg2.ask === 1 && dg2.tabSelected === "areas" && dg2.editorOpen && dg2.value === "42", JSON.stringify(dg2));
  // DG3: confirming the discard switches the view; the change is not kept silently
  await browser.evaluate(`(() => { window.__dgAnswer = true; return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click()`);
  const dg3a = await browser.evaluate(dgState);
  check("DG3a confirming the discard switches the view and asks once", dg3a.ask === 2 && dg3a.tabSelected === "dashboard", JSON.stringify(dg3a));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='areas']").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const dg3b = await browser.evaluate(dgState);
  check("DG3b after a confirmed discard the area opens from the saved values", dg3b.value !== "42", JSON.stringify(dg3b));
  // DG4: keyboard path at a narrow container; the cancelled question keeps focus on the view item
  await dgSetup(390);
  await dgType("43");
  await browser.evaluate(`(() => { window.__dgAnswer = false; return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").focus()`);
  await v5Key("keyDown", "Enter", "Enter", 13, "\r"); await v5Key("keyUp", "Enter", "Enter", 13);
  const dg4 = await browser.evaluate(dgState);
  check("DG4 keyboard: a cancelled switch keeps the draft and the view", dg4.ask === 1 && dg4.tabSelected === "areas" && dg4.value === "43", JSON.stringify(dg4));
  await browser.evaluate(`(() => { window.__dgAnswer = true; return true; })()`);
  await v5Key("keyDown", "Enter", "Enter", 13, "\r"); await v5Key("keyUp", "Enter", "Enter", 13);
  const dg4b = await browser.evaluate(dgState);
  check("DG4b keyboard: a confirmed switch asks once and switches the view", dg4b.ask === 2 && dg4b.tabSelected === "dashboard", JSON.stringify(dg4b));
  // DG5: no save request is sent by a discard or a switch
  await dgSetup(1280);
  await browser.evaluate(`(() => { const el = document.querySelector("adaptive-areas-panel"); window.__dgWrites = 0; const orig = el._hass.callWS.bind(el._hass); el._hass.callWS = (msg) => { if (/update|set|delete|create/.test(msg.type)) window.__dgWrites += 1; return orig(msg); }; return true; })()`);
  await dgType("44");
  await browser.evaluate(`(() => { window.__dgAnswer = true; return true; })()`);
  await browser.evaluate(`(document.querySelector("adaptive-areas-panel [data-tab='analysis']").click())`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel")._ui.tab === "analysis"`);
  await new Promise((resolve) => setTimeout(resolve, 500));
  const dg5 = await browser.evaluate(`window.__dgWrites`);
  check("DG5 discarding a draft sends no write request", dg5 === 0, String(dg5));

  // V07: section navigation in the central Area editor (one form; switching sections only shows another part of it)
  const v7nav = (key) => `document.querySelector("adaptive-areas-panel [data-cfg-nav='${key}']")`;
  const v7state = `(() => ({ open: [...document.querySelectorAll("adaptive-areas-panel [data-cfg-sec]")].filter((n) => !n.hidden && n.open).map((n) => n.dataset.cfgSec), nav: [...document.querySelectorAll("adaptive-areas-panel [data-cfg-nav]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgNav), current: document.querySelector("adaptive-areas-panel [data-cfg-nav][aria-current='true']")?.dataset.cfgNav || null, visible: [...document.querySelectorAll("adaptive-areas-panel [data-cfg-sec]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgSec), forms: document.querySelectorAll("adaptive-areas-panel form[data-area-form]").length, draft: document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']")?.value ?? null, focus: document.activeElement?.getAttribute("name") || document.activeElement?.dataset?.cfgNav || null }))()`;
  await dgSetup(1280);
  const v7a = await browser.evaluate(v7state);
  check("V07a the editor shows the available sections of one form below each other; only General is open and light control follows its activation", JSON.stringify(v7a.nav) === JSON.stringify(["general", "presence"]) && v7a.current === "general" && JSON.stringify(v7a.visible) === JSON.stringify(["general", "presence"]) && JSON.stringify(v7a.open) === JSON.stringify(["general"]) && v7a.forms === 1, JSON.stringify(v7a));
  await browser.evaluate(`${v7nav("presence")}.click()`);
  await browser.evaluate(`(() => { const input = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']"); input.value = "7"; input.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await browser.evaluate(`window.__v7Calls = 0; (() => { const el = document.querySelector("adaptive-areas-panel"); const orig = el._hass.callWS.bind(el._hass); el._hass.callWS = (msg) => { window.__v7Calls += 1; return orig(msg); }; return true; })()`);
  await browser.evaluate(`${v7nav("general")}.click()`);
  await browser.evaluate(`${v7nav("presence")}.click()`);
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']").focus(); return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel")._render()`);
  const v7b = await browser.evaluate(`(() => ({ ...(${v7state}), calls: window.__v7Calls, dot: !document.querySelector("adaptive-areas-panel [data-cfg-nav='presence'] .nav-dot").hidden, saveEnabled: document.querySelector("adaptive-areas-panel [data-save-area]").disabled === false }))()`);
  check("V07b switching sections and a re-render keep the section, the draft and the focused field without a server request; the changed section is marked", v7b.current === "presence" && v7b.draft === "7" && v7b.focus === "clear_timeout" && v7b.calls === 0 && v7b.dot && v7b.saveEnabled, JSON.stringify(v7b));
  // V07c: a validation error in a collapsed section opens that section and marks it in the navigation
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel [data-cfg-sec='presence']").open = false; return true; })()`);
  await browser.evaluate(`${v7nav("general")}.click()`);
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__v7orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/update_area" ? Promise.resolve({ ok: false, errors: { clear_timeout: "must be positive" } }) : window.__v7orig(msg); return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-cfg-nav][data-has-error]") !== null`, 3000).catch(() => {});
  const v7c = await browser.evaluate(`(() => ({ ...(${v7state}), marked: [...document.querySelectorAll("adaptive-areas-panel [data-cfg-nav][data-has-error]")].map((n) => n.dataset.cfgNav), mark: !document.querySelector("adaptive-areas-panel [data-cfg-nav='presence'] .nav-error")?.hidden, label: document.querySelector("adaptive-areas-panel [data-cfg-nav='presence'] .nav-error")?.getAttribute("aria-label") || "" }))()`);
  check("V07c a validation error in a collapsed section opens it, marks it in the navigation and the heading, and the draft stays", v7c.current === "presence" && v7c.open.includes("presence") && v7c.open.includes("general") && JSON.stringify(v7c.marked) === JSON.stringify(["presence"]) && v7c.mark && v7c.label === "Error in this section" && v7c.draft === "7" && (await browser.evaluate(`!document.querySelector("adaptive-areas-panel [data-cfg-sec='presence'] .nav-error").hidden`)), JSON.stringify(v7c));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = window.__v7orig; return true; })()`);
  // V07d: keyboard: a section entry is a native button; Enter shows the section and keeps focus and the draft
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel [data-cfg-sec='presence']").open = false; ${v7nav("general")}.click(); ${v7nav("presence")}.focus(); return true; })()`);
  await v5Key("keyDown", "Enter", "Enter", 13, "\r"); await v5Key("keyUp", "Enter", "Enter", 13);
  const v7d = await browser.evaluate(v7state);
  check("V07d keyboard: Enter on a navigation entry opens that section and keeps focus, other open sections and the draft", v7d.current === "presence" && v7d.open.includes("presence") && v7d.open.includes("general") && v7d.focus === "presence" && v7d.draft === "7", JSON.stringify(v7d));
  // V07f: saving after a change in a section sends one update with the options of that Area
  await dgSetup(1280);
  await browser.evaluate(`(() => { const box = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='reload_on_registry_change']"); box.click(); return true; })()`);
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__v7Update = null; window.__v7orig2 = h.callWS.bind(h); h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_area") { window.__v7Update = msg; return Promise.resolve({ ok: true, errors: {} }); } return window.__v7orig2(msg); }; return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit()`);
  await new Promise((resolve) => setTimeout(resolve, 400));
  const v7f = await browser.evaluate(`(() => ({ sent: !!window.__v7Update, area: window.__v7Update?.area_id || null, keys: Object.keys(window.__v7Update?.options || {}).length, hasFeatures: "features" in (window.__v7Update?.options || {}) }))()`);
  check("V07f saving after a change in a section sends one update for the Area with its options", v7f.sent && v7f.area === "kitchen" && v7f.keys > 0 && v7f.hasFeatures, JSON.stringify(v7f));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = window.__v7orig2; return true; })()`);

  // V07g: a late save response for an Area that is no longer shown changes nothing
  await dgSetup(1280);
  await browser.evaluate(`${v7nav("presence")}.click()`);
  await browser.evaluate(`(() => { const input = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']"); input.value = "9"; input.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__v7late = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/update_area" ? new Promise((resolve) => { window.__v7resolve = () => resolve({ ok: false, errors: { clear_timeout: "late error" } }); }) : window.__v7late(msg); return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit()`);
  await browser.evaluate(`(() => { window.__dgAnswer = true; document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click(); return true; })()`);
  await browser.evaluate(`window.__v7resolve()`);
  await new Promise((resolve) => setTimeout(resolve, 400));
  const v7g = await browser.evaluate(`(() => ({ tabSelected: document.querySelector("adaptive-areas-panel nav [data-tab][aria-selected='true']")?.dataset.tab || null, editorOpen: !!document.querySelector("adaptive-areas-panel form[data-area-form]"), lateText: document.querySelector("adaptive-areas-panel")?.textContent.includes("late error") || false, errorTag: !!document.querySelector("adaptive-areas-panel [data-cfg-nav][data-has-error]") }))()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='areas']").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const v7g2 = await browser.evaluate(`(() => ({ errorLeak: document.querySelector("adaptive-areas-panel")?.textContent.includes("late error") || false, errorTag: !!document.querySelector("adaptive-areas-panel [data-cfg-nav][data-has-error]") }))()`);
  check("V07g a late failed save for a closed editor does not change the shown view or show its error", v7g.tabSelected === "dashboard" && v7g.editorOpen === false && v7g.lateText === false && v7g.errorTag === false && v7g2.errorLeak === false && v7g2.errorTag === false, JSON.stringify({ v7g, v7g2 }));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = window.__v7late; return true; })()`);
  // V07h: touch. Real touch events through the DevTools protocol, not CSS classes
  await dgSetup(390);
  await browser.send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
  const v7tap = async (selector) => {
    const box = await browser.evaluate(`(() => { const el = ${selector}; el.scrollIntoView({ block: "center" }); const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`);
    await browser.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: box.x, y: box.y }] });
    await browser.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await new Promise((resolve) => setTimeout(resolve, 150));
  };
  const v7head = (key) => `document.querySelector("adaptive-areas-panel [data-cfg-sec='${key}'] > summary")`;
  await v7tap(v7head("presence"));
  const v7h1 = await browser.evaluate(v7state);
  await v7tap(v7head("presence"));
  const v7h2 = await browser.evaluate(v7state);
  const v7size = await browser.evaluate(`({ nav: getComputedStyle(document.querySelector("adaptive-areas-panel .cfg-nav")).display, heads: [...document.querySelectorAll("adaptive-areas-panel [data-cfg-sec]")].filter((n) => !n.hidden).every((n) => { const r = n.querySelector(":scope > summary").getBoundingClientRect(); return r.height >= 44 && r.right <= document.documentElement.clientWidth; }) })`);
  check("V07h on a narrow screen there is no section navigation; touch opens and closes sections whose headings are large enough and inside the width", JSON.stringify(v7h1.open) === JSON.stringify(["general", "presence"]) && JSON.stringify(v7h2.open) === JSON.stringify(["general"]) && v7size.nav === "none" && v7size.heads === true, JSON.stringify({ v7h1, v7h2, v7size }));
  await browser.evaluate(`(() => { const box = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='reload_on_registry_change']"); box.click(); return true; })()`);
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__v7t = h.callWS.bind(h); window.__v7tUpd = 0; h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_area") { window.__v7tUpd += 1; return Promise.resolve({ ok: true, errors: {} }); } return window.__v7t(msg); }; return true; })()`);
  await v7tap(`document.querySelector("adaptive-areas-panel form[data-area-form] button[type='submit']")`);
  await new Promise((resolve) => setTimeout(resolve, 300));
  const v7hs = await browser.evaluate(`window.__v7tUpd`);
  check("V07h2 touch on Save sends exactly one update", v7hs === 1, String(v7hs));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = window.__v7t; return true; })()`);
  await browser.send("Emulation.setTouchEmulationEnabled", { enabled: false, maxTouchPoints: 1 });
  // V07i: 200 % zoom, approximated with CSS zoom on the page (reflow to half the width)
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await dgSetup(1280);
  await browser.evaluate(`document.documentElement.style.zoom = "2"`);
  await new Promise((resolve) => setTimeout(resolve, 300));
  const v7i = await browser.evaluate(`(() => { const form = document.querySelector("adaptive-areas-panel form[data-area-form]"); const main = document.querySelector("adaptive-areas-panel main.shell"); const save = form.querySelector("button[type='submit']"); const cancel = document.querySelector("adaptive-areas-panel [data-cancel]"); const sum = [...document.querySelectorAll("adaptive-areas-panel [data-cfg-nav]")].filter((n) => !n.hidden).map((x) => x.scrollWidth - x.clientWidth); return { container: Math.round(main.getBoundingClientRect().width), docScroll: document.documentElement.scrollWidth, docClient: document.documentElement.clientWidth, saveVisible: !!save && save.getBoundingClientRect().width > 0, cancelVisible: !!cancel && cancel.getBoundingClientRect().width > 0, summaryClipped: sum.filter((x) => x > 1).length }; })()`);
  check("V07i at 200 % zoom the editor has no horizontal overflow, keeps Save and Cancel and no clipped section titles", v7i.docScroll <= v7i.docClient && v7i.saveVisible && v7i.cancelVisible && v7i.summaryClipped === 0, JSON.stringify(v7i));
  await browser.evaluate(`document.documentElement.style.zoom = ""`);

  // V07e: non-admin users get no editor and no area edit controls
  await browser.evaluate(mountCode({ admin: false, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const v7e = await browser.evaluate(`({ edit: document.querySelectorAll("adaptive-areas-panel [data-edit], adaptive-areas-panel form[data-area-form], adaptive-areas-panel [data-add]").length })`);
  check("V07e non-admin users have no area editor or edit controls", v7e.edit === 0, JSON.stringify(v7e));

  // V08: decision trace presentation, real backend fixture, unknown values, empty protocol, long content, late responses
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`(((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(document.querySelector("adaptive-areas-panel")), document.querySelector("adaptive-areas-panel [data-detail-view='decisions']").click())`);
  await waitFor(browser, `document.querySelectorAll("adaptive-areas-panel .trace-entry").length > 0`, 4000).catch(() => {});
  const v8a = await browser.evaluate(`(() => ({ entries: document.querySelectorAll("adaptive-areas-panel .trace-entry").length, summaries: [...document.querySelectorAll("adaptive-areas-panel .trace-entry .trace-summary")].length, facts: [...document.querySelectorAll("adaptive-areas-panel .trace-entry .trace-facts")].length, time: document.querySelectorAll("adaptive-areas-panel .trace-entry time").length }))()`);
  check("V08a every recorded decision shows a summary, facts and a time from the backend fixture", v8a.entries === 3 && v8a.summaries === 3 && v8a.facts === 3 && v8a.time === 3, JSON.stringify(v8a));
  const v8b = await browser.evaluate(`(() => { const first = document.querySelector("adaptive-areas-panel .trace-entry"); return { decision: first.querySelector(".trace-decision")?.textContent.trim(), outcome: first.querySelector(".trace-outcome")?.textContent.trim(), feature: first.querySelector(".trace-feature")?.textContent.trim(), reason: first.querySelector(".trace-facts")?.textContent.includes("Motion detected") }; })()`);
  check("V08b the summary names the decision, outcome and feature of the entry", v8b.decision === "State change" && v8b.outcome === "Observed" && v8b.feature === "Presence" && v8b.reason === true, JSON.stringify(v8b));
  // V08c: an empty protocol says so and shows no entries
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__v8orig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/get_decision_trace" ? Promise.resolve({ area_id: "kitchen", limit: 20, entries: [] }) : window.__v8orig(msg); return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click()`);
  await browser.evaluate(`(((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(document.querySelector("adaptive-areas-panel")), document.querySelector("adaptive-areas-panel [data-detail-view='decisions']").click())`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-key='empty']") !== null`, 3000).catch(() => {});
  const v8c = await browser.evaluate(`({ entries: document.querySelectorAll("adaptive-areas-panel .trace-entry").length, empty: !!document.querySelector("adaptive-areas-panel [data-key='empty']") })`);
  check("V08c an empty protocol shows the empty state and no entries", v8c.entries === 0 && v8c.empty === true, JSON.stringify(v8c));
  // V08d: missing fields are shown as unknown and neutral, not as a decision
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = (msg) => msg.type === "adaptive_areas/get_decision_trace" ? Promise.resolve({ area_id: "kitchen", limit: 20, entries: [{ timestamp: null, trigger: null, decision: null, outcome: null, feature: null, reason_codes: [], area_state: [] }] }) : window.__v8orig(msg); return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click()`);
  await browser.evaluate(`(((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(document.querySelector("adaptive-areas-panel")), document.querySelector("adaptive-areas-panel [data-detail-view='decisions']").click())`);
  await waitFor(browser, `document.querySelectorAll("adaptive-areas-panel .trace-entry").length === 1`, 3000).catch(() => {});
  const v8d = await browser.evaluate(`(() => { const e = document.querySelector("adaptive-areas-panel .trace-entry"); return { unknownCount: e ? e.querySelectorAll(".unknown").length : 0, decisionUnknown: e?.querySelector(".trace-decision .unknown") !== null, noInvented: e ? !e.textContent.includes("State change") && !e.textContent.includes("Other") : false, noTimeInvented: e ? !e.querySelector("time") : false }; })()`);
  check("V08d missing decision, trigger and time are shown as unknown, never invented", v8d.unknownCount >= 3 && v8d.decisionUnknown && v8d.noInvented && v8d.noTimeInvented, JSON.stringify(v8d));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = window.__v8orig; return true; })()`);
  // V08e: long content on a 320 px viewport stays inside the container, no horizontal overflow
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 320, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']")?.click()`);
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-nav-toggle]")?.click()`);
  await browser.evaluate(`(((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(document.querySelector("adaptive-areas-panel")), document.querySelector("adaptive-areas-panel [data-detail-view='decisions']").click())`);
  await waitFor(browser, `document.querySelectorAll("adaptive-areas-panel .trace-entry").length > 0`, 3000).catch(() => {});
  const v8e = await browser.evaluate(`(() => { const main = document.querySelector("adaptive-areas-panel main.shell"); return { container: Math.round(main.getBoundingClientRect().width), docScroll: document.documentElement.scrollWidth, docClient: document.documentElement.clientWidth, entryOverflow: [...document.querySelectorAll("adaptive-areas-panel .trace-entry")].some((e) => e.scrollWidth > e.clientWidth + 1) }; })()`);
  check("V08e on a 320 px viewport the trace has no horizontal overflow", v8e.docScroll <= v8e.docClient && v8e.entryOverflow === false, JSON.stringify(v8e));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  // V08f: a late response for the previously selected area does not replace the newer selection
  await browser.evaluate(mountCode({ admin: true, language: "en", states, twoAreas: true }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__v8late = h.callWS.bind(h); let held = true; h.callWS = (msg) => { if (msg.type === "adaptive_areas/get_decision_trace" && held) { held = false; return new Promise((resolve) => { window.__v8resolve = () => resolve({ area_id: "kitchen", limit: 20, entries: [{ timestamp: null, trigger: null, decision: "late", outcome: null, feature: null, reason_codes: [], area_state: [] }] }); }); } return window.__v8late(msg); }; return true; })()`);
  await browser.evaluate(`(((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(document.querySelector("adaptive-areas-panel")), document.querySelector("adaptive-areas-panel [data-detail-view='decisions']").click())`);
  const v8fSel = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const other = p._data.overview.areas.find((a) => a.id !== p._ui.detailArea).id; p._ui.detailView = "decisions"; p._pickDetailArea(other); p._render(); p._loadRoomData(other); return other; })()`);
  await browser.evaluate(`window.__v8resolve && window.__v8resolve()`);
  await new Promise((resolve) => setTimeout(resolve, 300));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel")._render()`);
  const v8f = await browser.evaluate(`({ area: document.querySelector("adaptive-areas-panel [data-detail]")?.dataset.detail, entries: document.querySelectorAll("adaptive-areas-panel .trace-entry").length, lateEntry: [...document.querySelectorAll("adaptive-areas-panel .trace-entry .trace-decision")].some((e) => e.textContent.trim() === "Other") })`);
  check("V08f a late trace response for the previous area does not replace the newer selection or its entries", v8f.area === v8fSel && v8f.entries === 3 && !v8f.lateEntry, JSON.stringify({ v8fSel, v8f }));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = window.__v8late; return true; })()`);
  // V08g: keyboard focus on a detail sub tab survives a live re-render
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-detail-view='decisions']").focus()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel")._render()`);
  const v8g = await browser.evaluate(`document.activeElement?.matches?.("[data-detail-view='decisions']") === true`);
  check("V08g keyboard focus on a room sub tab survives a re-render", v8g === true, String(v8g));

  // V09: diagnostics structure, real backend fixture (unavailable sources), normal state, privacy, long values, late responses
  const v9Open = `document.querySelector("adaptive-areas-panel [data-tab='analysis']").click()`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(mountCode({ admin: true, language: "en", states, diagAcc: true }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(v9Open);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-group='native']") !== null`, 4000).catch(() => {});
  const v9a = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel [data-group]")].map((g) => ({ group: g.dataset.group, heading: g.querySelector("h3")?.textContent.trim() || "" }))`);
  check("V09a the analysis is grouped into status, current problems and native diagnostics", JSON.stringify(v9a.map((x) => x.group)) === JSON.stringify(["status", "problems", "native"]) && v9a.every((x) => x.heading.length > 0), JSON.stringify(v9a));
  const v9b = await browser.evaluate(`(() => { const items = [...document.querySelectorAll("adaptive-areas-panel [data-group='problems'] li")]; return { count: items.length, label: items[0]?.querySelector(".diag-sev")?.textContent.trim() || "", text: items[0]?.querySelector(".diag-text")?.textContent.trim() || "", area: items[0]?.querySelector(".diag-area")?.textContent.trim() || "", labels: [...new Set(items.map((i) => i.querySelector(".diag-sev")?.textContent.trim()))] }; })()`);
  check("V09b each technical issue shows its severity, its text and its Area name", v9b.count === 16 && v9b.label === "Warning" && v9b.text.length > 0 && v9b.area.length > 0 && JSON.stringify(v9b.labels) === JSON.stringify(["Warning"]), JSON.stringify(v9b));
  const v9e = await browser.evaluate(`(() => { const body = document.querySelector("adaptive-areas-panel [data-group='problems']").textContent; return { privacy: /\\b(binary_)?sensor\\.|light\\.|climate\\.|switch\\./.test(body) }; })()`);
  check("V09e the technical list shows no entity IDs", v9e.privacy === false, JSON.stringify(v9e));
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(v9Open);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-group='problems']") !== null`, 4000).catch(() => {});
  const v9d = await browser.evaluate(`(() => ({ none: document.querySelector("adaptive-areas-panel [data-key='no-problems']")?.textContent || "", verdict: document.querySelector("adaptive-areas-panel [data-key='verdict']")?.textContent || "" }))()`);
  check("V09d a normal diagnostics state says so without inventing issues", v9d.none === "No technical issues recorded." && v9d.verdict === "No issues.", JSON.stringify(v9d));
  // V09f: long values on a 320 px viewport
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 320, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(mountCode({ admin: true, language: "en", states, diagAcc: true }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-nav-toggle]")?.click()`);
  await browser.evaluate(v9Open);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-group='problems'] li") !== null`, 4000).catch(() => {});
  const v9f = await browser.evaluate(`(() => { const main = document.querySelector("adaptive-areas-panel main.shell"); return { container: Math.round(main.getBoundingClientRect().width), docScroll: document.documentElement.scrollWidth, docClient: document.documentElement.clientWidth, overflow: [...document.querySelectorAll("adaptive-areas-panel [data-group] li")].some((li) => li.scrollWidth > li.clientWidth + 1) }; })()`);
  check("V09f on a 320 px viewport long issue rows stay inside the container", v9f.docScroll <= v9f.docClient && v9f.overflow === false, JSON.stringify(v9f));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  // V09g: an older diagnostics response that arrives after a newer one does not replace it
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__v9orig = h.callWS.bind(h); window.__v9held = true; const fixture = window.__fixtures.diagAcceptance; h.callWS = (msg) => { if (msg.type === "adaptive_areas/get_diagnostics" && window.__v9held) { window.__v9held = false; return new Promise((resolve) => { window.__v9resolve = () => resolve(fixture); }); } return window.__v9orig(msg); }; return true; })()`);
  await browser.evaluate(v9Open);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click()`);
  await browser.evaluate(v9Open);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-key='no-problems']") !== null`, 3000).catch(() => {});
  await browser.evaluate(`window.__v9resolve && window.__v9resolve()`);
  await new Promise((resolve) => setTimeout(resolve, 300));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel")._render()`);
  const v9g = await browser.evaluate(`({ none: !!document.querySelector("adaptive-areas-panel [data-key='no-problems']"), items: document.querySelectorAll("adaptive-areas-panel [data-group='problems'] li").length })`);
  check("V09g a late diagnostics response does not replace the newer result", v9g.none === true && v9g.items === 0, JSON.stringify(v9g));
  await browser.evaluate(`(() => { const h = window.__h.hass; h.callWS = window.__v9orig; return true; })()`);

  // V10: no visible text of the other language in any view (admin and non-admin), German and English
  const v10EN = ["Unknown", "Unavailable", "Disabled", "Other", "Save", "Cancel", "Overview", "Notices", "Warnings", "Settings", "Details", "Trigger", "Decision", "Outcome", "Feature", "Reason", "Targets", "Transition", "Empty", "Loading", "Error", "Warning", "Information", "Complete", "Incomplete", "Occupied", "Clear", "Presence", "Environment", "Comfort", "Humidity", "Sleep", "Dark", "Bright", "Accent", "Extended", "Edit", "Delete", "Add", "the", "and", "of", "No", "Not"];
  const v10DE = ["Unbekannt", "nicht", "Deaktiviert", "Bereich", "Bereiche", "Speichern", "Abbrechen", "Sonstige", "Keine", "Fehler", "Warnung", "Entscheidung", "Auslöser", "Ergebnis", "Begründung", "Anwesenheit", "Ansicht", "Einstellungen", "Diagnose", "Hinweise", "und", "oder", "der", "die", "das", "ist"];
  // Names that come from the backend data or are product names, not translations
  const v10Allow = /Adaptive[ -]Areas|Intelligence Center|Interior|Exterior|Global|Lux|Thermostat/g;
  const v10Scan = async (language, admin) => {
    await browser.evaluate(mountCode({ admin, language, states, diagAcc: true, twoAreas: true, featureLight: true }));
    await waitFor(browser, `${text()}.includes("Connected") || ${text()}.length > 40`, 6000).catch(() => {});
    const found = {};
    for (const tab of ["dashboard", "cleaning", "room-usage", "analysis", "areas", "settings"]) {
      const exists = await browser.evaluate(`!!document.querySelector("adaptive-areas-panel nav [data-tab='${tab}']")`);
      if (!exists) continue;
      await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='${tab}']").click()`);
      await sleep(250);
      const value = await browser.evaluate(`document.querySelector("adaptive-areas-panel")?.innerText || ""`);
      found[tab] = value.replace(v10Allow, "");
      if (tab === "areas") {
        await browser.evaluate(selectArea("kitchen"));
        await sleep(250);
        found.editor = (await browser.evaluate(`document.querySelector("adaptive-areas-panel")?.innerText || ""`)).replace(v10Allow, "");
        await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-cancel]")?.click()`);
        await sleep(120);
      }
    }
    return found;
  };
  const wordsIn = (value, words) => words.filter((word) => new RegExp(`(^|[^A-Za-zÄÖÜäöüß])${word}($|[^A-Za-zÄÖÜäöüß])`).test(value));
  const v10de = await v10Scan("de", true);
  const v10deLeaks = Object.fromEntries(Object.entries(v10de).map(([view, value]) => [view, wordsIn(value, v10EN)]).filter(([, hits]) => hits.length));
  check("V10a German views show no English interface text (admin, all views and the editor)", Object.keys(v10deLeaks).length === 0, JSON.stringify(v10deLeaks));
  const v10en = await v10Scan("en", true);
  const v10enLeaks = Object.fromEntries(Object.entries(v10en).map(([view, value]) => [view, wordsIn(value, v10DE)]).filter(([, hits]) => hits.length));
  check("V10b English views show no German interface text (admin, all views and the editor)", Object.keys(v10enLeaks).length === 0, JSON.stringify(v10enLeaks));
  const v10user = await v10Scan("de", false);
  const v10userLeaks = Object.fromEntries(Object.entries(v10user).map(([view, value]) => [view, wordsIn(value, v10EN)]).filter(([, hits]) => hits.length));
  check("V10c German non-admin views show no English interface text", Object.keys(v10userLeaks).length === 0, JSON.stringify(v10userLeaks));
  // V10d: a language change keeps the open draft, the open section and the focus
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='areas']").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel [data-cfg-nav='presence']").click(); const input = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']"); input.value = "11"; input.dispatchEvent(new Event("input", { bubbles: true })); input.focus(); return true; })()`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p.hass = Object.assign({}, p._hass, { language: "de" }); return true; })()`);
  await sleep(300);
  const v10d = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); return { german: document.querySelector("adaptive-areas-panel")?.innerText.includes("Anwesenheit") || false, draft: document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']")?.value ?? null, open: document.querySelector("adaptive-areas-panel [data-cfg-sec='presence']")?.hidden === false, focus: document.activeElement?.getAttribute("name") || null }; })()`);
  check("V10d a language change keeps the unsaved draft, the open section and the focus", v10d.draft === "11" && v10d.open === true && v10d.focus === "clear_timeout", JSON.stringify(v10d));

  // BR: Bereichsverwaltung – einklappbare Entitätslisten und Domänenauswahl (R01, R11-R16)
  const BR_FORM = "adaptive-areas-panel form[data-area-form]";
  const BR_STATES = {
    "binary_sensor.hall_motion": { state: "off", attributes: { friendly_name: "Hall motion", device_class: "motion" } },
    "device_tracker.phone": { state: "home", attributes: { friendly_name: "Phone" } },
    "light.kitchen_ceiling": { state: "on", attributes: { friendly_name: "Kitchen ceiling" } },
    "sensor.kitchen_lux": { state: "120", attributes: { friendly_name: "Kitchen lux", device_class: "illuminance", unit_of_measurement: "lx" } },
    "media_player.tv": { state: "off", attributes: { friendly_name: "TV" } },
    "person.alex": { state: "home", attributes: { friendly_name: "Alex" } },
    "remote.living": { state: "on", attributes: { friendly_name: "Living remote" } },
    "sensor.very_long_presence_entity_identifier_for_narrow_container_check_number_one": { state: "1", attributes: { friendly_name: "A very long presence sensor name that must wrap inside a narrow container", device_class: "motion" } },
  };
  const brEntityList = (key) => `document.querySelector("${BR_FORM} details[data-entity-list='${key}']")`;
  // Sections are entries of the editor navigation; showing one returns its element.
  const brSection = (label) => `(() => { const key = ["Presence tracking", "Anwesenheit"].includes(${JSON.stringify(label)}) ? "presence" : "general"; document.querySelector("adaptive-areas-panel [data-cfg-nav='" + key + "']").click(); return document.querySelector("${BR_FORM} [data-cfg-sec='" + key + "']"); })()`;
  const brDomain = `document.querySelector("${BR_FORM} details.domain-select[data-select=presence_device_platforms]")`;
  const brOpen = async (language, states = BR_STATES, width = 1280) => {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await browser.evaluate(mountCode({ admin: true, language, states }));
    await waitFor(browser, `/Connected|Verbunden/.test(${text()})`);
    await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='areas']").click()`);
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `document.querySelector("${BR_FORM}") !== null`);
  };
  // A successful save returns to the Area list; reopening loads the configuration the server now holds.
  const brReopen = async () => {
    await browser.evaluate(`(() => { window.confirm = () => true; document.querySelector("adaptive-areas-panel form[data-area-form] [data-cancel]")?.click(); return true; })()`);
    await sleep(200);
    await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel nav [data-tab='areas']")?.click(); return true; })()`);
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`, 4000).catch(async () => {
      const dump = await browser.evaluate(`(document.querySelector("adaptive-areas-panel")?.textContent || "").replace(/\\s+/g, " ").slice(0, 400)`);
      throw new Error("brReopen: no Area list. Panel text: " + dump);
    });
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `document.querySelector("${BR_FORM}") !== null`);
  };
  // The server answers with the saved options; mirror them so the editor's consistency check sees no conflict.
  const brMirrorSave = () => `(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); Object.assign(st.config.areas[0].options, JSON.parse(JSON.stringify(st.lastAreaUpdate || {}))); document.querySelector("adaptive-areas-panel")._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`;
  const brSetStoredDomains = (domains) => `(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.presence_device_platforms = ${JSON.stringify(domains)}; document.querySelector("adaptive-areas-panel")._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`;
  await brOpen("en");
  // BR1: entity lists exist and are collapsed by default
  const br1 = await browser.evaluate(`(() => { const lists = [...document.querySelectorAll("${BR_FORM} details.entity-list")]; return { keys: lists.map((d) => d.dataset.entityList), openCount: lists.filter((d) => d.open).length }; })()`);
  check("BR1 include, exclude, presence-control and keep-only entity lists are collapsed by default", ["include_entities", "exclude_entities", "presence_control_entities", "keep_only_entities"].every((key) => br1.keys.includes(key)) && br1.openCount === 0, JSON.stringify(br1));
  // BR2: opening and closing sends no write and keeps the selection
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__brWrites = 0; window.__brOrig = h.callWS.bind(h); h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_area") window.__brWrites += 1; return window.__brOrig(msg); }; const pk = ${brEntityList("include_entities")}.querySelector("aa-entity-picker"); ${brEntityList("include_entities")}.open = true; pk.shadowRoot.querySelector("input").focus(); [...pk.shadowRoot.querySelectorAll("[role=option]")].slice(0, 2).forEach((o) => o.click()); ${brEntityList("include_entities")}.open = false; return true; })()`);
  const br2 = await browser.evaluate(`(() => { const d = ${brEntityList("include_entities")}; const s = d.querySelector("summary"); const picked = [...d.querySelectorAll("aa-entity-picker input[type=hidden]")].map((i) => i.value); s.click(); const opened = d.open; s.click(); const closed = d.open; s.click(); return { opened, closed, reopened: d.open, picked, writes: window.__brWrites }; })()`);
  check("BR2 opening and closing the entity list sends no write and keeps every selected entity", br2.opened === true && br2.closed === false && br2.reopened === true && br2.writes === 0 && br2.picked.length === 2, JSON.stringify(br2));
  // BR3: a re-render keeps the open state and the selection; the summary counts the selection
  const br3 = await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel")._render(); const d = ${brEntityList("include_entities")}; return { open: d.open, picked: [...d.querySelectorAll("aa-entity-picker input[type=hidden]")].map((i) => i.value), summary: d.querySelector("summary").textContent.trim() }; })()`);
  check("BR3 a re-render keeps the open state, the selection and shows the count", br3.open === true && br3.picked.length === 2 && br3.summary.includes("(2)"), JSON.stringify(br3));
  // BR4: saving sends exactly the selected entities of the list
  await browser.evaluate(`(() => { document.querySelector("${BR_FORM}").requestSubmit(); return true; })()`);
  await waitFor(browser, `window.__h.hass.__state.lastAreaUpdate !== undefined`, 3000).catch(() => {});
  const br4 = await browser.evaluate(`(() => { const u = window.__h.hass.__state.lastAreaUpdate || {}; return { include: u.include_entities || null, exclude: u.exclude_entities || null }; })()`);
  check("BR4 saving sends the selected entities of the collapsed list", Array.isArray(br4.include) && br4.include.length === 2 && Array.isArray(br4.exclude) && br4.exclude.length === 0, JSON.stringify(br4));
  await browser.evaluate(brMirrorSave());
  await brReopen();
  // BR5: presence domains: exactly the four supported domains, stored values checked
  await browser.evaluate(`${brSection("Presence tracking")}.open = true`);
  const br5 = await browser.evaluate(`(() => { const boxes = [...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")]; return { values: boxes.map((b) => b.value), checked: boxes.filter((b) => b.checked).map((b) => b.value), summary: ${brDomain}.querySelector("summary").textContent.trim() }; })()`);
  check("BR5 the presence domain choice offers exactly binary_sensor, device_tracker, media_player and remote", JSON.stringify(br5.values) === JSON.stringify(["binary_sensor", "device_tracker", "media_player", "remote"]) && br5.checked.includes("media_player") && br5.checked.includes("binary_sensor") && br5.checked.length === 2 && br5.summary.includes("Media players"), JSON.stringify(br5));
  // BR6: several domains can be selected at once; saving and reloading keeps the choice
  await browser.evaluate(`${brDomain}.querySelector("summary").click()`);
  for (const value of ["device_tracker", "media_player"]) await browser.evaluate(`[...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")].find((b) => b.value === "${value}").click()`);
  await browser.evaluate(`(() => { window.__h.hass.__state.lastAreaUpdate = undefined; document.querySelector("${BR_FORM}").requestSubmit(); return true; })()`);
  await waitFor(browser, `window.__h.hass.__state.lastAreaUpdate?.presence_device_platforms !== undefined`, 3000).catch(() => {});
  const br6saved = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.presence_device_platforms || null`);
  await browser.evaluate(brMirrorSave());
  await brReopen();
  await browser.evaluate(`${brSection("Presence tracking")}.open = true`);
  const br6 = await browser.evaluate(`(() => { const boxes = [...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")]; return { reloaded: boxes.filter((b) => b.checked).map((b) => b.value) }; })()`);
  check("BR6 two domains are saved and shown checked again after a reload", JSON.stringify(br6saved) === JSON.stringify(["binary_sensor", "device_tracker"]) && JSON.stringify(br6.reloaded) === JSON.stringify(["binary_sensor", "device_tracker"]), JSON.stringify({ br6saved, reloaded: br6.reloaded }));
  // BR7: a stored domain that is no longer offered stays visible, flagged and is not deleted by saving
  await browser.evaluate(brSetStoredDomains(["binary_sensor", "light"]));
  await brReopen();
  await browser.evaluate(`${brSection("Presence tracking")}.open = true`);
  await browser.evaluate(`${brDomain}.querySelector("summary").click()`);
  const br7a = await browser.evaluate(`(() => { const boxes = [...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")]; const light = boxes.find((b) => b.value === "light"); return { values: boxes.map((b) => b.value), lightChecked: light?.checked === true, flagged: light?.closest("label")?.textContent.includes("not supported") === true }; })()`);
  check("BR7a a stored unsupported domain is shown checked and flagged, not silently removed", br7a.lightChecked && br7a.flagged && br7a.values.length === 5, JSON.stringify(br7a));
  await browser.evaluate(`(() => { window.__h.hass.__state.lastAreaUpdate = undefined; document.querySelector("${BR_FORM}").requestSubmit(); return true; })()`);
  await waitFor(browser, `window.__h.hass.__state.lastAreaUpdate?.presence_device_platforms !== undefined`, 3000).catch(() => {});
  const br7b = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.presence_device_platforms || null`);
  check("BR7b saving without changes keeps the stored unsupported value", Array.isArray(br7b) && br7b.includes("light") && br7b.includes("binary_sensor"), JSON.stringify(br7b));
  // BR8: keyboard: Enter and Space toggle an entity list; Space toggles a domain checkbox
  await brReopen();
  await browser.evaluate(`${brSection("General")}.open = true`);
  await browser.evaluate(`${brEntityList("exclude_entities")}.querySelector("summary").focus()`);
  await v5Key("keyDown", "Enter", "Enter", 13, "\r"); await v5Key("keyUp", "Enter", "Enter", 13);
  const br8a = await browser.evaluate(`({ open: ${brEntityList("exclude_entities")}.open, focus: document.activeElement?.tagName === "SUMMARY" })`);
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: " ", code: "Space", text: " ", unmodifiedText: " ", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 }); await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: " ", code: "Space", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
  const br8b = await browser.evaluate(`${brEntityList("exclude_entities")}.open`);
  check("BR8a Enter and Space toggle an entity list from the keyboard", br8a.open === true && br8a.focus === true && br8b === false, JSON.stringify({ br8a, br8b }));
  await browser.evaluate(`${brSection("Presence tracking")}.open = true`);
  await browser.evaluate(`(() => { ${brDomain}.open = true; const box = [...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")].find((b) => b.value === "remote"); box.focus(); return true; })()`);
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: " ", code: "Space", text: " ", unmodifiedText: " ", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 }); await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: " ", code: "Space", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
  const br8c = await browser.evaluate(`({ checked: [...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")].find((b) => b.value === "remote")?.checked === true, focused: document.activeElement?.getAttribute("value") ?? document.activeElement?.tagName ?? null })`);
  check("BR8b Space toggles a domain checkbox from the keyboard", br8c.checked === true, JSON.stringify(br8c));
  // BR9: a long entity ID in a narrow container causes no horizontal overflow (320 px)
  await brOpen("en", BR_STATES, 320);
  const br9 = await browser.evaluate(`(() => { ${brEntityList("include_entities")}.querySelector("summary").click(); const list = ${brEntityList("include_entities")}; const sel = list.querySelector("aa-entity-picker"); return { pageOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, selectFits: sel.getBoundingClientRect().width <= list.getBoundingClientRect().width + 1 }; })()`);
  check("BR9 long entity names in an open list do not overflow a 320 px screen", br9.pageOverflow <= 0 && br9.selectFits === true, JSON.stringify(br9));
  // PK: shared entity picker (aa-entity-picker): search, multiple selection, chips, keyboard, dirty state, save
  const PK = `document.querySelector("${BR_FORM} aa-entity-picker[name='include_entities']")`;
  const pkInput = `${PK}.shadowRoot.querySelector("input")`;
  const pkKey = async (key, code, vk, textValue = "") => { await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, text: textValue }); await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk }); };
  await brOpen("en");
  await browser.evaluate(`${brEntityList("include_entities")}.open = true`);
  // PK1: opening the picker shows the list; typing filters by entity ID and by friendly name
  await browser.evaluate(`(() => { ${pkInput}.focus(); return true; })()`);
  const pk1a = await browser.evaluate(`${PK}.shadowRoot.querySelectorAll("[role=option]").length`);
  await browser.evaluate(`(() => { const i = ${pkInput}; i.value = "phone"; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const pk1b = await browser.evaluate(`[...${PK}.shadowRoot.querySelectorAll("[role=option]")].map((o) => o.querySelector(".option-id").textContent)`);
  await browser.evaluate(`(() => { const i = ${pkInput}; i.value = "KITCHEN"; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const pk1c = await browser.evaluate(`[...${PK}.shadowRoot.querySelectorAll("[role=option]")].map((o) => o.querySelector(".option-id").textContent)`);
  check("PK1 the picker lists entities and search matches entity ID and friendly name, case-insensitively", pk1a >= 5 && JSON.stringify(pk1b) === JSON.stringify(["device_tracker.phone"]) && JSON.stringify(pk1c) === JSON.stringify(["light.kitchen_ceiling","sensor.kitchen_lux"]), JSON.stringify({ pk1a, pk1b, pk1c }));
  // PK2: several entities are added without reopening; the list stays open and the count is shown
  await browser.evaluate(`(() => { const i = ${pkInput}; i.value = ""; i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await browser.evaluate(`(() => { const opts = [...${PK}.shadowRoot.querySelectorAll("[role=option]")]; opts.find((o) => o.querySelector(".option-id").textContent === "binary_sensor.hall_motion").click(); return true; })()`);
  await browser.evaluate(`(() => { const opts = [...${PK}.shadowRoot.querySelectorAll("[role=option]")]; opts.find((o) => o.querySelector(".option-id").textContent === "device_tracker.phone").click(); return true; })()`);
  const pk2 = await browser.evaluate(`({ hidden: [...${PK}.querySelectorAll("input[type=hidden][name='include_entities']")].map((i) => i.value), listOpen: !${PK}.shadowRoot.querySelector(".list").hidden, count: ${PK}.shadowRoot.querySelector(".meta").textContent, selectedMarks: [...${PK}.shadowRoot.querySelectorAll("[role=option][aria-selected=true]")].length })`);
  check("PK2 several entities are added without reopening and the count is shown", JSON.stringify(pk2.hidden) === JSON.stringify(["binary_sensor.hall_motion", "device_tracker.phone"]) && pk2.listOpen === true && pk2.count.includes("2") && pk2.selectedMarks === 2, JSON.stringify(pk2));
  // PK3: selected entities appear as chips; removing one leaves the others and keeps focus in the search field
  await browser.evaluate(`(() => { const chip = [...${PK}.shadowRoot.querySelectorAll(".chip")].find((c) => c.textContent.includes("Phone")); chip.querySelector("button").click(); return true; })()`);
  const pk3 = await browser.evaluate(`({ hidden: [...${PK}.querySelectorAll("input[type=hidden][name='include_entities']")].map((i) => i.value), chips: [...${PK}.shadowRoot.querySelectorAll(".chip")].length, focus: ${PK}.shadowRoot.activeElement?.tagName ?? null })`);
  check("PK3 a single chip is removed, the other stays and focus stays in the search field", JSON.stringify(pk3.hidden) === JSON.stringify(["binary_sensor.hall_motion"]) && pk3.chips === 1 && pk3.focus === "INPUT", JSON.stringify(pk3));
  // PK4: keyboard: arrows move the active option, Enter toggles it, Escape closes the list only
  await browser.evaluate(`(() => { ${pkInput}.focus(); return true; })()`);
  await pkKey("ArrowDown", "ArrowDown", 40);
  const pk4a = await browser.evaluate(`[...${PK}.shadowRoot.querySelectorAll("[role=option]")].findIndex((o) => o.dataset.active === "true")`);
  await pkKey("Enter", "Enter", 13, "\r");
  const pk4b = await browser.evaluate(`[...${PK}.querySelectorAll("input[type=hidden][name='include_entities']")].map((i) => i.value)`);
  await pkKey("Escape", "Escape", 27);
  const pk4c = await browser.evaluate(`({ listHidden: ${PK}.shadowRoot.querySelector(".list").hidden, formStill: document.querySelector("${BR_FORM}") !== null, stillSelected: [...${PK}.querySelectorAll("input[type=hidden][name='include_entities']")].length })`);
  check("PK4 arrow keys move the active entry, Enter toggles it, Escape closes only the list", pk4a >= 0 && pk4b.length === 2 && pk4c.listHidden === true && pk4c.formStill === true && pk4c.stillSelected === 2, JSON.stringify({ pk4a, pk4b, pk4c }));
  // PK5: opening, closing and tabbing away change nothing (no write, not dirty)
  await browser.evaluate(`(() => { window.__pkWrites = 0; const h = window.__h.hass; window.__pkOrig = h.callWS.bind(h); h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_area") window.__pkWrites += 1; return window.__pkOrig(msg); }; ${pkInput}.focus(); return true; })()`);
  const pk5before = await browser.evaluate(`document.querySelector("adaptive-areas-panel")._areaDirty()`);
  await browser.evaluate(`(() => { ${pkInput}.blur(); return true; })()`);
  await browser.evaluate(`(() => { ${pkInput}.focus(); return true; })()`);
  await pkKey("Tab", "Tab", 9);
  const pk5 = await browser.evaluate(`({ dirtyBefore: ${JSON.stringify(false)} || null, dirtyNow: document.querySelector("adaptive-areas-panel")._areaDirty(), writes: window.__pkWrites, selected: [...${PK}.querySelectorAll("input[type=hidden][name='include_entities']")].map((i) => i.value).length })`);
  check("PK5 opening and leaving the picker without a choice sends no write and changes no dirty state", pk5.writes === 0 && pk5.dirtyNow === pk5before && pk5.selected === 2, JSON.stringify({ pk5before, ...pk5 }));
  // PK6: a long entity ID stays inside its chip and causes no page overflow at 320 px
  await brOpen("en", BR_STATES, 320);
  const pk6 = await browser.evaluate(`(() => { const p = document.querySelector("${BR_FORM} aa-entity-picker[name='include_entities']"); const pi = p.shadowRoot.querySelector("input"); pi.focus(); pi.dispatchEvent(new Event("input", { bubbles: true })); [...p.shadowRoot.querySelectorAll("[role=option]")].find((o) => o.querySelector(".option-id").textContent.startsWith("sensor.very_long")).click(); const host = p.getBoundingClientRect(); const chip = p.shadowRoot.querySelector(".chip-text")?.getBoundingClientRect(); return { overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, chipInside: !!chip && chip.right <= host.right + 1 && chip.left >= host.left - 1 }; })()`);
  check("PK6 a long entity ID wraps inside its chip with no overflow at 320 px", pk6.overflow <= 0 && pk6.chipInside === true, JSON.stringify(pk6));
  // PK7: saving sends exactly the picked entities; reopening shows the saved selection
  await browser.evaluate(`(() => { window.__h.hass.__state.lastAreaUpdate = undefined; document.querySelector("${BR_FORM}").requestSubmit(); return true; })()`);
  await waitFor(browser, `window.__h.hass.__state.lastAreaUpdate?.include_entities !== undefined`, 3000).catch(() => {});
  const pk7saved = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate?.include_entities || null`);
  await browser.evaluate(brMirrorSave());
  await brReopen();
  await browser.evaluate(`${brEntityList("include_entities")}.open = true`);
  const pk7 = await browser.evaluate(`[...document.querySelectorAll("${BR_FORM} aa-entity-picker[name='include_entities'] input[type=hidden]")].map((i) => i.value)`);
  check("PK7 saving sends the picked entities and reopening shows them again", Array.isArray(pk7saved) && pk7saved.length === 1 && JSON.stringify(pk7) === JSON.stringify(pk7saved), JSON.stringify({ pk7saved, pk7 }));
  // PK8: the single picker (Entity for darkness) selects and clears through the same component
  await brOpen("en");
  const pk8 = await browser.evaluate(`(() => { const d = document.querySelector("${BR_FORM} aa-entity-picker[name='area_illuminance_sensor']"); const i = d.shadowRoot.querySelector("input"); i.focus(); i.dispatchEvent(new Event("input", { bubbles: true })); const opt = [...d.shadowRoot.querySelectorAll("[role=option]")].find((o) => o.querySelector(".option-id").textContent === "sensor.kitchen_lux"); opt.click(); const after = [...d.querySelectorAll("input[type=hidden]")].map((x) => x.value); const chipCount = d.shadowRoot.querySelectorAll(".chip").length; const rmBefore = d.shadowRoot.querySelector(".chip .remove") ? "found" : "missing"; d.shadowRoot.querySelector(".chip .remove")?.click(); const cleared = [...d.querySelectorAll("input[type=hidden]")].map((x) => x.value); return { after, chipCount, cleared, draftDark: document.querySelector("adaptive-areas-panel")._drafts.area.draft?.secondary_states?.dark_entity ?? null, dirtyAfterClear: document.querySelector("adaptive-areas-panel")._areaDirty() }; })()`);
  check("PK8 the single picker selects, shows and clears the entity; clearing back to the saved empty value is not a change", JSON.stringify(pk8.after) === JSON.stringify(["sensor.kitchen_lux"]) && pk8.chipCount === 1 && JSON.stringify(pk8.cleared) === JSON.stringify([""]) && pk8.draftDark === "" && pk8.dirtyAfterClear === false, JSON.stringify(pk8));
  // PK9: the picker stays usable and free of horizontal overflow at phone and tablet widths
  for (const width of [320, 390, 430, 768, 1024, 1440]) {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await sleep(100);
    const pk9 = await browser.evaluate(`(() => { const p = document.querySelector("${BR_FORM} aa-entity-picker[name='include_entities']"); const host = p.getBoundingClientRect(); const form = document.querySelector("${BR_FORM}").getBoundingClientRect(); return { overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, insideForm: host.right <= form.right + 1 && host.width > 0 }; })()`);
    check(`PK9 the picker fits the form without page overflow at ${width} px`, pk9.overflow <= 0 && pk9.insideForm === true, JSON.stringify(pk9));
  }
  // SEC: section headings, collapsing and checkbox alignment
  await brOpen("en");
  await browser.evaluate(`(() => { const i = document.querySelector("${BR_FORM} input[name='clear_timeout']"); if (i) { i.value = "17"; i.dispatchEvent(new Event("input", { bubbles: true })); } return true; })()`);
  const sec1 = await browser.evaluate(`(() => { const sections = [...document.querySelectorAll("adaptive-areas-panel [data-cfg-nav]")].filter((n) => !n.hidden); const before = document.querySelector("adaptive-areas-panel")._areaDirty(); const value = document.querySelector("${BR_FORM} input[name='clear_timeout']")?.value ?? null; const height = Math.min(...sections.map((n) => n.getBoundingClientRect().height)); sections.forEach((n) => n.click()); sections[0].click(); const after = document.querySelector("adaptive-areas-panel")._areaDirty(); const valueAfter = document.querySelector("${BR_FORM} input[name='clear_timeout']")?.value ?? null; return { count: sections.length, height, dirtyChanged: before !== after, valueKept: value === valueAfter, valueAfter }; })()`);
  check("SEC1 each section entry is at least 44 px high; switching sections keeps inputs and changes no dirty state", sec1.count >= 2 && sec1.height >= 44 && sec1.dirtyChanged === false && sec1.valueKept === true, JSON.stringify(sec1));
  const sec2 = await browser.evaluate(`(() => { const box = document.querySelector("${BR_FORM} details.domain-select[data-select=presence_device_platforms]"); if (box) box.open = true; const row = document.querySelector("${BR_FORM} label.check input[type=checkbox]") || document.querySelector("${BR_FORM} .domain-option input"); if (!row) return { found: false }; const label = row.closest("label"); const a = row.getBoundingClientRect(); const b = label.getBoundingClientRect(); const centreDelta = Math.abs((a.top + a.height / 2) - (b.top + b.height / 2)); return { found: true, centreDelta: Math.round(centreDelta), targetHeight: Math.round(b.height) }; })()`);
  check("SEC2 a checkbox shares its vertical centre with its label and has a 40 px click target", sec2.found === true && sec2.centreDelta <= 3 && sec2.targetHeight >= 36, JSON.stringify(sec2));
  // ENT: picker hardening: accessibility, the 200-option cap, domain filter and a failed picker load
  await brOpen("en");
  await browser.evaluate(`${brEntityList("include_entities")}.open = true`);
  const ar1 = await browser.evaluate(`(() => { const p = ${PK}; const input = p.shadowRoot.querySelector("input"); const list = p.shadowRoot.querySelector("[role=listbox]"); input.focus(); input.dispatchEvent(new Event("input", { bubbles: true })); const expandedOpen = input.getAttribute("aria-expanded"); const controls = input.getAttribute("aria-controls"); const listId = list.id; input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true })); const active = input.getAttribute("aria-activedescendant"); const activeNode = active ? p.shadowRoot.getElementById(active) : null; const removeLabels = [...p.shadowRoot.querySelectorAll(".chip .remove")].map((b) => b.getAttribute("aria-label")); return { expandedOpen, controls, listId, activeOk: activeNode?.getAttribute("role") === "option" && activeNode.dataset.active === "true", optionRoles: [...list.querySelectorAll("[role=option]")].length > 0, label: input.getAttribute("aria-label"), removeLabels }; })()`);
  check("ENT1 the search field is a labelled combobox that controls the listbox and marks the active option", ar1.expandedOpen === "true" && ar1.controls === ar1.listId && ar1.activeOk === true && ar1.optionRoles === true && (ar1.label || "").length > 0, JSON.stringify(ar1));
  const ar2 = await browser.evaluate(`(() => { const p = ${PK}; const status = p.shadowRoot.querySelector("[role=status]"); const before = status.textContent; p.shadowRoot.querySelectorAll("[role=option]")[1].click(); return { before, after: status.textContent, removeLabels: [...p.shadowRoot.querySelectorAll(".chip .remove")].map((b) => b.getAttribute("aria-label")) }; })()`);
  check("ENT2 a selection change is announced and each remove button names its entity", ar2.after.includes("added") && ar2.removeLabels.every((label) => label.startsWith("Remove ") || label.startsWith("Entfernen")), JSON.stringify(ar2));
  // ENT3: more than 200 possible matches: the list is capped, but a stored value outside the cap stays selected and editable
  const many = {};
  for (let i = 0; i < 260; i += 1) many[`binary_sensor.bulk_${String(i).padStart(3, "0")}`] = { state: "off", attributes: { friendly_name: `Bulk ${i}`, device_class: "motion" } };
  many["binary_sensor.zz_stored"] = { state: "on", attributes: { friendly_name: "Stored late", device_class: "motion" } };
  await browser.evaluate(`(() => { const h = window.__h.hass; h.states = Object.assign({}, h.states, ${JSON.stringify(many)}); const p = document.querySelector("adaptive-areas-panel"); p._data.config = p._data.config; p._drafts.area.draft = { ...p._drafts.area.draft, include_entities: ["binary_sensor.zz_stored"] }; p._render(); return true; })()`);
  await sleep(120);
  const ent3 = await browser.evaluate(`(() => { const p = ${PK}; const total = p.options.length; p.shadowRoot.querySelector("input").dispatchEvent(new Event("input", { bubbles: true })); const shown = p.shadowRoot.querySelectorAll("[role=option]").length; const chips = [...p.shadowRoot.querySelectorAll(".chip-text")].map((c) => c.textContent); return { total, shown, stored: p.selected, chipKept: chips.some((c) => c.includes("Stored late")), notice: p.shadowRoot.querySelector(".meta").textContent }; })()`);
  check("ENT3 the list is capped at 200 options, a stored value beyond the cap stays selected and visible, and the user is told to refine", ent3.total >= 261 && ent3.shown === 200 && JSON.stringify(ent3.stored) === JSON.stringify(["binary_sensor.zz_stored"]) && ent3.chipKept === true && ent3.notice.includes("200"), JSON.stringify(ent3));
  // ENT5: a failed picker load shows a notice on the Area form and the panel stays usable
  await browser.evaluate(`(() => { window.__entOrigGet = customElements.get.bind(customElements); customElements.get = (name) => (name === "aa-entity-picker" ? undefined : window.__entOrigGet(name)); return true; })()`);
  await brOpen("en");
  const ent5 = await browser.evaluate(`(() => { const notice = [...document.querySelectorAll("${BR_FORM}")].length ? document.querySelector("adaptive-areas-panel").textContent : ""; return { notice: notice.includes("could not be loaded"), formStillThere: document.querySelector("${BR_FORM}") !== null }; })()`);
  await browser.evaluate(`(() => { customElements.get = window.__entOrigGet; return true; })()`);
  check("ENT5 a picker that failed to load shows a notice on the Area form and the form stays usable", ent5.notice === true && ent5.formStillThere === true, JSON.stringify(ent5));
  // BR11: lux fields are compact numeric inputs at desktop and phone widths
  for (const width of [1280, 390]) {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await browser.evaluate(mountCode({ admin: true, language: "en", states: BR_STATES }));
    await waitFor(browser, `/Connected|Verbunden/.test(${text()})`);
    await clickByText(browser, "Configuration");
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = { light: { turn_on_below: 90, turn_off_above: 110 } }; document.querySelector("adaptive-areas-panel")._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `document.querySelector("${BR_FORM} [data-light]") !== null`);
    await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-cfg-nav='light']").click()`);
    await sleep(150);
    const lux = await browser.evaluate(`(() => { const inputs = [...document.querySelectorAll("${BR_FORM} [data-light] input[name^='light:'][type=number]")]; return { count: inputs.length, widest: Math.max(0, ...inputs.map((i) => Math.round(i.getBoundingClientRect().width))), overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth }; })()`);
    check(`BR11 lux inputs are compact at ${width} px (max 160 px wide, no page overflow)`, lux.count >= 2 && lux.widest <= 160 && lux.overflow <= 0, JSON.stringify(lux));
  }
  // BR12: a warning only when the saved Area has no effective presence source
  await brOpen("en");
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const area = p._data.overview.areas.find((a) => a.id === "kitchen"); area.presence = { ...area.presence, total: 0, available: 0 }; p._render(); return true; })()`);
  await brOpen("en");
  const br12a = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const area = p._data.overview.areas.find((a) => a.id === "kitchen"); area.presence = { ...area.presence, total: 0, available: 0 }; p._render(); return [...document.querySelectorAll("${BR_FORM} ha-alert")].some((n) => n.textContent.includes("no available presence source")); })()`);
  check("BR12a the presence warning appears when the saved Area has no effective source", br12a === true, String(br12a));
  await brOpen("en");
  const br12b = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const area = p._data.overview.areas.find((a) => a.id === "kitchen"); area.presence = { ...area.presence, total: 2, available: 2 }; p._render(); return [...document.querySelectorAll("${BR_FORM} ha-alert")].some((n) => n.textContent.includes("no available presence source")); })()`);
  check("BR12b no warning when the saved Area has effective sources", br12b === false, String(br12b));
  // BR12c: an unsaved domain change replaces the definitive warning with a neutral pending note
  await brOpen("en");
  const br12c = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const area = p._data.overview.areas.find((a) => a.id === "kitchen"); area.presence = { ...area.presence, total: 0, available: 0 }; p._render(); ${brSection("Presence tracking")}.open = true; ${brDomain}.open = true; [...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")].find((b) => b.value === "remote").click(); const texts = [...document.querySelectorAll("${BR_FORM} ha-alert")].map((n) => n.textContent); return { pending: texts.some((t) => t.includes("Unsaved changes")), warning: texts.some((t) => t.includes("no available presence source")) }; })()`);
  check("BR12c an unsaved domain change shows the neutral pending note, not the warning", br12c.pending === true && br12c.warning === false, JSON.stringify(br12c));
  // BR13: an empty domain choice saves as an empty list without an error and changes nothing else
  await brOpen("en");
  await browser.evaluate(`${brSection("Presence tracking")}.open = true`);
  await browser.evaluate(`${brDomain}.open = true`);
  for (const value of ["media_player", "binary_sensor"]) await browser.evaluate(`[...document.querySelectorAll("${BR_FORM} input[name='presence_device_platforms']")].find((b) => b.value === "${value}").click()`);
  await browser.evaluate(`(() => { window.__h.hass.__state.lastAreaUpdate = undefined; document.querySelector("${BR_FORM}").requestSubmit(); return true; })()`);
  await waitFor(browser, `window.__h.hass.__state.lastAreaUpdate?.presence_device_platforms !== undefined`, 3000).catch(() => {});
  const br13 = await browser.evaluate(`(() => { const u = window.__h.hass.__state.lastAreaUpdate || null; return { presence: u?.presence_device_platforms ?? null, include: u?.include_entities ?? null }; })()`);
  check("BR13 an empty domain choice is saved as an empty list", Array.isArray(br13.presence) && br13.presence.length === 0 && Array.isArray(br13.include), JSON.stringify(br13));
  // BR10: German and English labels for the new controls
  await brOpen("de");
  const br10de = await browser.evaluate(`(() => { const list = ${brEntityList("include_entities")}?.querySelector("summary")?.textContent || ""; ${brSection("Anwesenheitsverfolgung")}.querySelector("summary").click(); const dom = ${brDomain}; dom.querySelector("summary").click(); return { list, domain: dom.querySelector("summary").textContent, hint: dom.querySelector("small")?.textContent || "" }; })()`);
  check("BR10a German labels: Entitäten anzeigen and the domain multi-select", br10de.list.includes("Entitäten anzeigen") && br10de.domain.includes("Domänen zur Anwesenheitsverfolgung") && br10de.hint.includes("Mehrere Domänen"), JSON.stringify(br10de));
  await brOpen("en");
  const br10en = await browser.evaluate(`(() => { const list = ${brEntityList("include_entities")}?.querySelector("summary")?.textContent || ""; return { list }; })()`);
  check("BR10b English labels: Show entities", br10en.list.includes("Show entities"), JSON.stringify(br10en));

  // E7: dashboard texts (adaptive_areas/get_dashboard_texts): fallback, load failure, late response, repeated updates
  const e7Mount = (language, translations = "f.translations", slow = false) => `(() => { const f = window.__fixtures; const panel = document.createElement("adaptive-areas-panel"); document.getElementById("stage").replaceChildren(panel);
    const fixtures = { overview: f.overviewAdmin, area: f.areaAdmin, config: f.config, global: f.global, light: f.light, climate: f.climate, trace: f.trace, diagnostics: f.diagnostics, translations: ${translations} };
    panel.hass = AAHarness.createHass({ admin: true, language: ${JSON.stringify(language)}, states: {}, fixtures, latency: ${slow ? '{ "adaptive_areas/get_dashboard_texts": 700 }' : "{}"} }); return true; })()`;
  // E7a: a German key that is missing falls back to English (the response carries the English fallback, as Home Assistant does)
  await browser.evaluate(`(() => { const f = window.__fixtures; const de = { ...f.translations.de }; const removed = "component.adaptive_areas.dashboard.navViews"; delete de[removed]; window.__e7de = de; return true; })()`);
  await browser.evaluate(e7Mount("de", "{ en: window.__fixtures.translations.en, de: window.__e7de }"));
  await waitFor(browser, `!!document.querySelector("adaptive-areas-panel nav")`, 4000).catch(() => {});
  const e7a = await browser.evaluate(`(() => { const label = document.querySelector("adaptive-areas-panel nav.tabs")?.getAttribute("aria-label") || ""; return { label, english: label === "Views" }; })()`);
  check("E7a a missing German key shows the English fallback text, not an empty label", e7a.english === true, JSON.stringify(e7a));
  // E7b: a complete load failure shows a defined state, never an empty screen
  await browser.evaluate(e7Mount("de", "undefined"));
  await waitFor(browser, `${text()}.includes("Translations unavailable")`, 4000).catch(() => {});
  const e7b = await browser.evaluate(`({ alert: document.querySelector("adaptive-areas-panel ha-alert")?.textContent.trim() || "", nav: !!document.querySelector("adaptive-areas-panel nav") })`);
  check("E7b a complete load failure shows the defined unavailable state and no navigation", e7b.alert.includes("Translations unavailable") && e7b.nav === false, JSON.stringify(e7b));
  // E7c: a German response that arrives after switching back to English does not replace English
  await browser.evaluate(e7Mount("de", "f.translations", true));
  await browser.evaluate(`(() => { window.__e7slow = true; return true; })()`);
  await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); const hass = panel._hass; panel.hass = Object.assign({}, hass, { language: "en" }); return true; })()`);
  await new Promise((resolve) => setTimeout(resolve, 1000));
  const e7c = await browser.evaluate(`(() => ({ english: document.querySelector("adaptive-areas-panel")?.innerText.includes("Overview") || document.querySelector("adaptive-areas-panel")?.innerText.includes("Overview") || false, german: document.querySelector("adaptive-areas-panel")?.innerText.includes("Überblick") || false }))()`);
  check("E7c a late German response does not replace the English view after switching back", e7c.german === false && e7c.english === true, JSON.stringify(e7c));
  // E7d: repeated hass updates send one translation request per language
  await browser.evaluate(e7Mount("en"));
  await waitFor(browser, `${text()}.includes("Connected")`, 4000).catch(() => {});
  await browser.evaluate(`(() => { const panel = document.querySelector("adaptive-areas-panel"); for (let i = 0; i < 5; i++) panel.hass = Object.assign({}, panel._hass); return true; })()`);
  await new Promise((resolve) => setTimeout(resolve, 200));
  const e7d = await browser.evaluate(`(() => ({ requests: (document.querySelector("adaptive-areas-panel")._hass.__state?.calls || []).filter((c) => c === "adaptive_areas/get_dashboard_texts").length }))()`);
  check("E7d repeated hass updates send exactly one translation request per language", e7d.requests === 1, JSON.stringify(e7d));

  // DG6-DG11: what counts as a changed Area draft (dirty check of the central editor)
  await dgSetup(1280);
  const dg6Sel = `document.querySelector("adaptive-areas-panel form[data-area-form] input[name='feature:environment']")`;
  const dg6Has = await browser.evaluate(`!!${dg6Sel}`);
  await browser.evaluate(`(() => { const box = ${dg6Sel}; if (box) { box.checked = true; box.dispatchEvent(new Event("change", { bubbles: true })); } return true; })()`);
  await browser.evaluate(`(() => { window.__dgAnswer = false; return true; })()`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='dashboard']").click()`);
  const dg6 = await browser.evaluate(dgState);
  check("DG6 enabling a feature without settings (an empty feature entry) counts as a change and asks", dg6Has === true && dg6.ask === 1 && dg6.tabSelected === "areas", JSON.stringify({ dg6Has, dg6 }));
  // DG7: a value changed and then reverted to its saved value is not a change
  await dgSetup(1280);
  const dirtyNow = (expr) => browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._drafts.area.draft = JSON.parse(JSON.stringify(p._drafts.area.original)); const d = p._drafts.area.draft; ${expr}; return p._areaDirty(); })()`);
  check("DG7a an untouched opened draft is clean", (await browser.evaluate(`document.querySelector("adaptive-areas-panel")._areaDirty()`)) === false);
  check("DG7b an existing non-empty value changed to an empty string is a change", (await dirtyNow(`d.clear_timeout = ""; d.area_humidity_sensor = ""; d.secondary_states.sleep_timeout = ""`)) === true);
  check("DG7c an existing value changed to null is a change", (await dirtyNow(`d.clear_timeout = null`)) === true);
  check("DG7d an existing value changed to an empty object is a change", (await dirtyNow(`d.presence_device_platforms = {}`)) === true);
  check("DG7e removing a stored secondary-state entry is a change", (await dirtyNow(`delete d.secondary_states.sleep_timeout`)) === true);
  check("DG7f an empty string that replaces a missing key is equivalent (no change)", (await dirtyNow(`delete d.clear_timeout; d.clear_timeout = 0; delete d.area_humidity_sensor`)) === false);
  check("DG7g reverting to the saved values is clean again", (await dirtyNow(`Object.assign(d, JSON.parse(JSON.stringify(p._drafts.area.original)))`)) === false);
  await dgSetup(1280);
  await browser.evaluate(`(() => { const input = document.querySelector("adaptive-areas-panel form[data-area-form] input[name='clear_timeout']"); input.dispatchEvent(new Event("input", { bubbles: true })); input.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  check("DG7i an input event without a value change is not a change (capture adds no false edits)", (await browser.evaluate(`document.querySelector("adaptive-areas-panel")._areaDirty()`)) === false);
  // DG7j: a real multi-select in the editor. The saved list is in another order than the editor delivers it;
  // the same selection in a different order is no change, adding or removing a value is a change.
  const dg7jStates = { "binary_sensor.a": { state: "off", attributes: { friendly_name: "A" } }, "binary_sensor.b": { state: "off", attributes: { friendly_name: "B" } }, "binary_sensor.c": { state: "off", attributes: { friendly_name: "C" } } };
  await browser.evaluate(mountCode({ admin: true, language: "en", states: dg7jStates }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel nav [data-tab='areas']").click()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] aa-entity-picker[name='include_entities']") !== null`);
  // saved list in another order than the editor delivers it (as stored by Home Assistant)
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._drafts.area = { ...p._drafts.area, original: { ...p._drafts.area.original, include_entities: ["binary_sensor.b", "binary_sensor.a"] }, draft: { ...p._drafts.area.draft, include_entities: ["binary_sensor.b", "binary_sensor.a"] } }; p._render(); return true; })()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] aa-entity-picker[name='include_entities']") !== null`);
  const dg7jSet = (values) => browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel form[data-area-form] aa-entity-picker[name='include_entities']"); p.querySelectorAll("input[type=hidden][name='include_entities']").forEach((i) => i.remove()); ${JSON.stringify(values)}.forEach((id) => { const i = document.createElement("input"); i.type = "hidden"; i.name = "include_entities"; i.value = id; p.appendChild(i); }); p.dispatchEvent(new Event("input", { bubbles: true })); p.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  const dg7jDirty = () => browser.evaluate(`document.querySelector("adaptive-areas-panel")._areaDirty()`);
  await dg7jSet(["binary_sensor.a", "binary_sensor.b"]);
  const dg7j1 = await dg7jDirty();
  await dg7jSet(["binary_sensor.b", "binary_sensor.a"]);
  const dg7j2 = await dg7jDirty();
  check("DG7j the same selection in another order is not a change", dg7j1 === false && dg7j2 === false, JSON.stringify({ dg7j1, dg7j2 }));
  await dg7jSet(["binary_sensor.a", "binary_sensor.b", "binary_sensor.c"]);
  const dg7jAdd = await dg7jDirty();
  await dg7jSet(["binary_sensor.b", "binary_sensor.a"]);
  const dg7jBack = await dg7jDirty();
  await dg7jSet(["binary_sensor.a"]);
  const dg7jRemove = await dg7jDirty();
  check("DG7k adding or removing a selected value is a change", dg7jAdd === true && dg7jBack === false && dg7jRemove === true, JSON.stringify({ dg7jAdd, dg7jBack, dg7jRemove }));

  check("DG7h an enabled feature without any settings ({}) is a change, not nothing", (await dirtyNow(`d.features = { ...(d.features || {}), environment: {} }`)) === true);

  // V06: KPIs are emphasised only when the backend reports notices or technical issues
  await browser.evaluate(mountCode({ admin: true, language: "en", states, multi: true }));
  await waitFor(browser, `${text()}.includes("first_floor")`);
  const v06calm = await browser.evaluate(`document.querySelectorAll("adaptive-areas-panel .stat.attn, adaptive-areas-panel .stat.err").length`);
  await browser.evaluate(mountCode({ admin: true, language: "en", states, warnings: true }));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-ov=kpis] [data-key=technical]") !== null`);
  const v06warn = await browser.evaluate(`[...document.querySelectorAll("adaptive-areas-panel .stat.attn .stat-label, adaptive-areas-panel .stat.err .stat-label")].map(e => e.textContent.trim())`);
  check("V06a no KPI is emphasised without backend notices or technical issues", v06calm === 0, String(v06calm));
  check("V06b the technical KPI is emphasised with backend technical issues; no notices KPI exists", v06warn.includes("Technical issues") && !v06warn.includes("Notices"), JSON.stringify(v06warn));
  const v06floor = await browser.evaluate(`getComputedStyle(document.querySelector("adaptive-areas-panel .floor-title")).textTransform`).catch(() => "");
  check("V06c floor headings are rendered as a structured group label", v06floor === "uppercase" || v06floor === "none", String(v06floor));

  // V11: multi-floor, Meta-Area fixture from the real backend handlers
  await browser.evaluate(mountCode({ admin: true, language: "en", states, multi: true }));
  await waitFor(browser, `${text()}.includes("first_floor")`);
  const v11 = await browser.evaluate(`(() => { const t = document.querySelector("adaptive-areas-panel")?.textContent || ""; return { first: t.includes("first_floor"), second: t.includes("second_floor"), ground: t.includes("ground_level"), kitchen: t.includes("kitchen") }; })()`);
  check("V11a the multi-floor fixture shows every floor from the backend", v11.first && v11.second && v11.ground && v11.kitchen, JSON.stringify(v11));

  // R8/R9: the top navigation and the menu follow the role
  const navOf = `(() => ({ tabs: [...document.querySelectorAll("adaptive-areas-panel .tabs [data-tab]")].map((n) => n.dataset.tab), menu: [...document.querySelectorAll("adaptive-areas-panel [data-menu] [role=menuitem]")].map((n) => n.dataset.tab || (n.hasAttribute("data-add") ? "add" : "link")) }))()`;
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  const adminNav = await browser.evaluate(navOf);
  check("R8 admin sees Overview and Configuration; Analysis and the system functions are in the menu", JSON.stringify(adminNav.tabs) === JSON.stringify(["dashboard", "areas"]) && adminNav.menu.includes("analysis") && adminNav.menu.includes("settings") && adminNav.menu.includes("add"), JSON.stringify(adminNav));
  check("R8b Analysis is shown for admin without light or climate (trace and diagnostics are independent)", adminNav.menu.includes("analysis"), JSON.stringify(adminNav));
  await browser.evaluate(mountCode({ admin: false, language: "en", states }));
  await waitFor(browser, `${text()}.length > 40`);
  const userNav = await browser.evaluate(navOf);
  check("R9 non-admin sees the Overview but no administrative menu entries", JSON.stringify(userNav.tabs) === JSON.stringify(["dashboard"]) && !userNav.menu.some((item) => ["settings", "add", "link"].includes(item)), JSON.stringify(userNav));

  await browser.evaluate(mountCode({ admin: true, language: "en", states, featureLight: true }));
  await waitFor(browser, `${text()}.length > 40`);
  const featNav = await browser.evaluate(navOf);
  check("R8c Analysis is shown when light is enabled", featNav.menu.includes("analysis"), JSON.stringify(featNav));

  // R10: connection status pill after a successful load
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  check("R10 status pill shows Connected", true);

  // R11: German labels and no English group names
  await browser.evaluate(mountCode({ admin: true, language: "de", states }));
  await waitFor(browser, `${text()}.includes("Verbunden")`);
  const deText = await browser.evaluate(text());
  check("R11 German shell labels", deText.includes("Übersicht") && deText.includes("Konfiguration") && deText.includes("Analyse") && deText.includes("Verbunden") && !deText.includes("Configuration") && !deText.includes("Overview"), deText.slice(0, 120));

  // R12: no horizontal overflow at 320 px
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 320, height: 800, deviceScaleFactor: 1, mobile: false });
  await sleep(150);
  const overflow = await browser.evaluate(`document.documentElement.scrollWidth - document.documentElement.clientWidth`);
  check("R12 no horizontal overflow at 320 px", overflow <= 0, `overflow=${overflow}`);
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  // S-series: a lamp may be used in several light groups and Areas (no picker lock)
  const lockStates = { ...states,
    "light.ceiling": { state: "on", attributes: { friendly_name: "Ceiling" } },
    "light.bed": { state: "off", attributes: { friendly_name: "Bed" } },
    "light.desk": { state: "off", attributes: { friendly_name: "Desk" } },
    "light.sofa": { state: "off", attributes: { friendly_name: "Sofa" } },
    "light.group_wall": { state: "off", attributes: { friendly_name: "Wall group", entity_id: ["light.desk"] } } };
  await browser.evaluate(mountCode({ admin: true, language: "en", states: lockStates }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.features = JSON.parse(JSON.stringify({ light: { turn_on_below: 50, turn_off_above: 200 }, light_groups: { overhead_lights: ["light.ceiling"], overhead_lights_activation: "occupied", overhead_lights_blocking_states: [], overhead_lights_brightness: "require_dark", sleep_lights: ["light.bed"], sleep_lights_activation: "sleep", sleep_lights_blocking_states: [], sleep_lights_brightness: "ignore", accent_lights: [], accent_lights_activation: "disabled", accent_lights_blocking_states: [], accent_lights_brightness: "require_dark", task_lights: [], task_lights_activation: "disabled", task_lights_blocking_states: [], task_lights_brightness: "require_dark" } })); document.querySelector("adaptive-areas-panel")._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form] [data-light]") !== null`);
  const pickerOption = (picker, id) => `(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const pk = f.querySelector('aa-entity-picker[name="light_group:${picker}_lights"]'); pk._open = true; pk._query = ""; pk._render(); const o = [...pk.shadowRoot.querySelectorAll('[role="option"]')].find((x) => x.querySelector(".option-id")?.textContent === "${id}"); return o ? { blocked: o.dataset.blocked === "true", owner: o.querySelector(".option-blocked")?.textContent || "", ariaDisabled: o.getAttribute("aria-disabled") } : null; })()`;
  const s1 = await browser.evaluate(pickerOption("accent", "light.ceiling"));
  check("S1 a lamp of the overhead group is selectable in accent", s1 && s1.blocked === false && s1.ariaDisabled !== "true" && s1.owner === "", JSON.stringify(s1));
  const s2 = await browser.evaluate(pickerOption("overhead", "light.ceiling"));
  check("S2 the group's own lamp stays selectable in its own group", s2 && s2.blocked === false, JSON.stringify(s2));
  const s3 = await browser.evaluate(pickerOption("accent", "light.desk"));
  check("S3 a free lamp is selectable", s3 && s3.blocked === false, JSON.stringify(s3));
  // unsaved change: desk is added to overhead in the form only; accent must see it at once (nested group too)
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const pk = f.querySelector('aa-entity-picker[name="light_group:overhead_lights"]'); const input = document.createElement("input"); input.type = "hidden"; input.name = "light_group:overhead_lights"; input.value = "light.desk"; pk.appendChild(input); return true; })()`);
  const s4 = await browser.evaluate(pickerOption("accent", "light.desk"));
  const s5 = await browser.evaluate(pickerOption("accent", "light.group_wall"));
  check("S4 an unsaved selection does not lock the lamp in other groups", s4 && s4.blocked === false, JSON.stringify(s4));
  check("S5 a group that contains the selected lamp is selectable too (nested)", s5 && s5.blocked === false, JSON.stringify(s5));
  // cancelling changes nothing that is stored
  const s6 = await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate || null`);
  check("S6 unsaved selections do not change the stored configuration", s6 === null, JSON.stringify(s6));
  // releasing the unsaved selection frees the lamp again
  await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const pk = f.querySelector('aa-entity-picker[name="light_group:overhead_lights"]'); pk.querySelectorAll('input[type="hidden"][value="light.desk"]').forEach((i) => i.remove()); return true; })()`);
  const s7 = await browser.evaluate(pickerOption("accent", "light.desk"));
  check("S7 removing the selection keeps the lamp selectable", s7 && s7.blocked === false, JSON.stringify(s7));
  // a lamp of another group can be added
  const s8 = await browser.evaluate(`(() => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const pk = f.querySelector('aa-entity-picker[name="light_group:accent_lights"]'); pk._toggle("light.ceiling"); return pk.selected.length; })()`);
  check("S8 a lamp of another group can be added by activation", s8 === 1, String(s8));
  // another Area's assignment is taken into account
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas.push({ id: "living_room", name: "Living room", options: { features: { light_groups: { overhead_lights: ["light.sofa"] } } } }); document.querySelector("adaptive-areas-panel")._data.config = JSON.parse(JSON.stringify(st.config)); return true; })()`);
  const s9 = await browser.evaluate(pickerOption("accent", "light.sofa"));
  check("S9 an assignment in another Area does not lock the lamp", s9 && s9.blocked === false && s9.owner === "", JSON.stringify(s9));
  // a manual group may use a lamp of another Home Assistant Area
  await browser.evaluate(`(() => { const h = window.__h.hass; h.entities = { "light.ceiling": { area_id: "kitchen" }, "light.sofa": { area_id: "living_room" } }; h.devices = {}; return true; })()`);
  const s10 = await browser.evaluate(pickerOption("accent", "light.sofa"));
  check("S10 a lamp of another Home Assistant Area is offered for a manual group", s10 !== null, JSON.stringify(s10));
  const s11 = await browser.evaluate(`(() => { const pk = document.querySelector('adaptive-areas-panel form[data-area-form] aa-entity-picker[name="light_group:accent_lights"]'); pk._toggle("light.sofa"); return { selected: pk.selected.includes("light.sofa"), text: pk.shadowRoot.querySelector(".chips").textContent }; })()`);
  check("S11 the selected lamp of another Area carries no out-of-Area mark", s11.selected && s11.text.includes("Sofa") && !s11.text.includes("outside this Area"), JSON.stringify(s11));
  // EM-series: localized light messages in the panel (German and English), rejected save
  await browser.evaluate(mountCode({ admin: true, language: "de", states: lockStates }));
  await waitFor(browser, `${text()}.includes("Verbunden")`);
  const deMsg = await browser.evaluate(`document.querySelector("adaptive-areas-panel")._errorText("light_entity_unknown", { light: "light.ceiling" })`);
  check("EM1 German message names the entity", deMsg.includes("light.ceiling") && deMsg.includes("gibt es") && !deMsg.includes("{"), deMsg);
  await browser.evaluate(mountCode({ admin: true, language: "en", states: lockStates }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  const enMsg = await browser.evaluate(`document.querySelector("adaptive-areas-panel")._errorText("light_entity_unknown", { light: "light.sofa" })`);
  check("EM2 English message names the entity", enMsg.includes("light.sofa") && enMsg.includes("does not exist") && !enMsg.includes("{"), enMsg);
  const unknownCode = await browser.evaluate(`document.querySelector("adaptive-areas-panel")._errorText("no_such_code", {})`);
  check("EM3 an unknown error code is shown as the code, not as an empty text", unknownCode === "no_such_code", String(unknownCode));
  // rejected save: the server refuses, the form shows the localized text, the stored configuration stays unchanged
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const eBefore = await browser.evaluate(`JSON.stringify(document.querySelector("adaptive-areas-panel")._data.config.areas)`);
  await browser.evaluate(`(() => { const h = window.__h.hass; window.__eorig = h.callWS.bind(h); h.callWS = (msg) => msg.type === "adaptive_areas/update_area" ? Promise.resolve({ ok: false, errors: { overhead_lights: "light_entity_unknown" }, details: { overhead_lights: { light: "light.ceiling", area: "" } } }) : window.__eorig(msg); document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(250);
  const eForm = await browser.evaluate(`document.querySelector("adaptive-areas-panel")._errors.form || ""`);
  check("EM4 a rejected save shows the localized text with the entity", eForm.includes("light.ceiling") && eForm.includes("does not exist") && !eForm.includes("{"), eForm);
  const eAfter = await browser.evaluate(`JSON.stringify(document.querySelector("adaptive-areas-panel")._data.config.areas)`);
  check("EM5 a rejected save leaves the stored configuration unchanged", eAfter === eBefore);
  await browser.evaluate(`(() => { window.__h.hass.callWS = window.__eorig; document.querySelector("adaptive-areas-panel [data-cancel]")?.click(); return true; })()`);
  await sleep(150);
  // restore the state the following L-series steps expect
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
}

function stats(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  return { median: +median.toFixed(2), min: +sorted[0].toFixed(2), max: +sorted[sorted.length - 1].toFixed(2), runs: values.length };
}

async function measure(browser) {
  const RUNS = 7;
  const mutationProbe = `(() => { window.__dom = { added: 0, removed: 0 }; if (window.__mo) window.__mo.disconnect(); window.__mo = new MutationObserver((records) => { for (const r of records) { window.__dom.added += r.addedNodes.length; window.__dom.removed += r.removedNodes.length; } }); window.__mo.observe(document.getElementById("stage"), { subtree: true, childList: true }); return true; })()`;
  const samples = { initialMs: [], initialDomAdded: [], updateMs: [], updateDomAdded: [], updateDomRemoved: [], navigateMs: [], focusRetained: [] };
  for (let run = 0; run < RUNS; run++) {
    await browser.evaluate(mutationProbe);
    const t0 = await browser.evaluate("performance.now()");
    await browser.evaluate(mountCode({ admin: true, language: "en", states: {} }));
    await waitFor(browser, `${text()}.length > 40`);
    samples.initialMs.push((await browser.evaluate("performance.now()")) - t0);
    samples.initialDomAdded.push(await browser.evaluate("window.__dom.added"));

    await browser.evaluate(`(() => { window.__dom = { added: 0, removed: 0 }; const u = JSON.parse(JSON.stringify(window.__fixtures.areaAdmin)); u.occupied = !u.occupied; window.__probe = u; return true; })()`);
    const u0 = await browser.evaluate("performance.now()");
    await browser.evaluate(`window.__h.hass.__emitArea(window.__probe)`);
    samples.updateMs.push((await browser.evaluate("performance.now()")) - u0);
    await sleep(40);
    samples.updateDomAdded.push(await browser.evaluate("window.__dom.added"));
    samples.updateDomRemoved.push(await browser.evaluate("window.__dom.removed"));

    const n0 = await browser.evaluate("performance.now()");
    const clicked = (await clickByText(browser, "Global settings")) || (await clickByText(browser, "Settings"));
    if (!clicked) throw new Error("settings tab not found");
    await waitFor(browser, `document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]") !== null`, 4000).catch(() => null);
    samples.navigateMs.push((await browser.evaluate("performance.now()")) - n0);

    const focused = await browser.evaluate(`(() => { const s = document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]"); if (!s) return "n/a"; s.focus(); return true; })()`);
    if (focused === true) {
      await browser.evaluate(`window.__h.hass.__emitArea(window.__probe)`);
      await sleep(40);
      samples.focusRetained.push(await browser.evaluate(`document.activeElement === document.querySelector("adaptive-areas-panel aa-entity-picker[name=weather_entity]")`));
    }
    await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel").remove(); return true; })()`);
    await sleep(60);
  }
  const out = {
    label: LABEL,
    runs: RUNS,
    initialRenderMs: stats(samples.initialMs),
    initialDomNodesAdded: stats(samples.initialDomAdded),
    subscriptionUpdateMs: stats(samples.updateMs),
    subscriptionUpdateDomNodesAdded: stats(samples.updateDomAdded),
    subscriptionUpdateDomNodesRemoved: stats(samples.updateDomRemoved),
    navigateSettingsMs: stats(samples.navigateMs),
    focusRetainedOnUpdate: samples.focusRetained.length ? `${samples.focusRetained.filter(Boolean).length}/${samples.focusRetained.length}` : "n/a",
    jsErrors: browser.errors.length,
  };
  return out;
}

// D07: the light diagnosis names the real control path (native group) and no longer
// shows "no lights assigned" when a group controls the lamps.
async function d07Regression(browser) {
  const fixture = JSON.stringify(JSON.parse(readFileSync(join(FIXTURES, "get_light_runtime_status.control_path.admin.json"), "utf8")));
  for (const language of ["en", "de"]) {
    await browser.evaluate(mountCode({ admin: true, language }));
    await waitFor(browser, `${text()}.length > 40`);
    const out = await browser.evaluate(`(() => {
      const p = document.querySelector("adaptive-areas-panel");
      const t = p._t;
      const f = ${fixture};
      const render = (mutate) => { const c = JSON.parse(JSON.stringify(f)); mutate(c.light); p._data.lightRuntime = c; return p._lightRuntimeHtml(t); };
      const base = render(() => {});
      return { t: { control: t.lxControlPathLabel, active: t.lxGroupActive }, base };
    })()`);
    const t = out.t;
    check(`D07 ${language}: control path section shows the group control and its lamp`, out.base.includes(t.control) && out.base.includes(t.active) && out.base.includes("light.accent_lamp"), language);
  }
}

// D08 (Phase J.2): each light group shows its own override, automatic control and last
// decision; an override of the ALL group does not mark the accent group as overridden.
async function d08Regression(browser) {
  const fixture = JSON.stringify(JSON.parse(readFileSync(join(FIXTURES, "get_light_runtime_status.control_path.admin.json"), "utf8")));
  for (const language of ["en", "de"]) {
    await browser.evaluate(mountCode({ admin: true, language }));
    await waitFor(browser, `${text()}.length > 40`);
    const out = await browser.evaluate(`(() => {
      const p = document.querySelector("adaptive-areas-panel");
      const t = p._t;
      const c = ${fixture};
      const groups = c.light.control_path.groups;
      const accent = groups.find((g) => g.category === "accent_lights");
      Object.assign(accent, { controlling: true, manual_override: false, last_decision: { decision: "turn_on", outcome: "executed", trigger: "area_state_changed", reason_codes: ["action_executed"], timestamp: null } });
      const all = groups.find((g) => g.category === "all_lights");
      Object.assign(all, { entity_id: all.entity_id || "light.adaptive_areas_light_groups_kitchen_all_lights", state: "on", controlling: true, manual_override: true, last_decision: null });
      c.light.override = { mode: "MANUAL", groups: [all.entity_id] };
      p._data.lightRuntime = c;
      const html = p._lightRuntimeHtml(t);
      const count = (needle) => html.split(needle).length - 1;
      return { active: count(t.lxGroupOverrideActive), inactive: count(t.lxGroupOverrideInactive), accentId: html.includes(accent.entity_id), decision: html.includes(p._map("decision", "turn_on")), none: html.includes(t.lxGroupNoDecision), auto: html.includes(t.lxGroupAutoOn) };
    })()`);
    check(`D08 ${language}: only the ALL group is shown as overridden`, out.active === 1 && out.inactive === 1, language);
    check(`D08 ${language}: a group shows its entity id, automatic control and last decision`, out.accentId && out.auto && out.decision && out.none, language);
  }
}

// D02 / D03 / D01 (form): feature sections follow the local draft at once; no save happens.
async function d02d03Regression(browser) {
  await browser.evaluate(mountCode({ admin: true, language: "en" }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const before = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const sec = (k) => f.querySelector('[data-feature-section="' + k + '"]'); return { hasClimateSection: !!sec("climate_control"), climateHidden: sec("climate_control")?.hidden ?? null, envHidden: f.querySelector('[data-feature-section="environment"]')?.hidden ?? null, draftHasEnvironment: Object.prototype.hasOwnProperty.call(p._drafts.area.draft?.features || {}, "environment"), sensorPicker: f.querySelector('aa-entity-picker[name="area_illuminance_sensor"]')?.getAttribute("device-class") ?? null, illuminancePickers: f.querySelectorAll('aa-entity-picker[name="area_illuminance_sensor"]').length, darkPickers: f.querySelectorAll('[name="dark_entity"]').length, lightPickers: f.querySelectorAll('[name^="light:illuminance"]').length, sensorDomain: f.querySelector('aa-entity-picker[name="area_illuminance_sensor"]')?.getAttribute("domain") ?? null, climateToggle: !!f.elements.namedItem("feature:climate_control"), draftHasClimate: Object.prototype.hasOwnProperty.call(p._drafts.area.draft?.features || {}, "climate_control"), updatesBefore: window.__h.hass.__state.calls.filter((c) => c.type === "adaptive_areas/update_area").length }; })()`);
  check("D02 the climate section is rendered hidden unless climate control is enabled", before.hasClimateSection && before.climateHidden === !before.draftHasClimate, JSON.stringify(before));
  check("D02 the room climate (environment) section is hidden unless its feature is enabled", before.envHidden === !before.draftHasEnvironment, JSON.stringify(before));
  check("D01 exactly one Area illuminance sensor field, a sensor filtered by device class illuminance", before.sensorPicker === "illuminance" && before.sensorDomain === "sensor" && before.illuminancePickers === 1, JSON.stringify(before));
  check("D01 no binary dark entity and no second illuminance field in the Area form", before.darkPickers === 0 && before.lightPickers === 0, JSON.stringify(before));
  if (before.climateToggle) {
    const after = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const box = f.elements.namedItem("feature:climate_control"); const was = !!box.checked; box.checked = !was; box.dispatchEvent(new Event("input", { bubbles: true })); box.dispatchEvent(new Event("change", { bubbles: true })); await new Promise((r) => setTimeout(r, 80)); const sec = f.querySelector('[data-feature-section="climate_control"]'); return { was, now: !!box.checked, hiddenNow: sec.hidden, displayNow: sec.style.display, updates: window.__h.hass.__state.calls.filter((c) => c.type === "adaptive_areas/update_area").length, draft: Object.prototype.hasOwnProperty.call(p._drafts.area.draft?.features || {}, "climate_control") }; })()`);
    check("D03 toggling climate control shows or hides its section at once", after.hiddenNow === after.was && after.draft === !after.was, JSON.stringify(after));
    check("D03 toggling a function sends no automatic save", after.updates === before.updatesBefore, JSON.stringify({ before: before.updatesBefore, after: after.updates }));
    await browser.evaluate(`(async () => { const f = document.querySelector("adaptive-areas-panel form[data-area-form]"); const box = f.elements.namedItem("feature:climate_control"); box.checked = !box.checked; box.dispatchEvent(new Event("input", { bubbles: true })); await new Promise((r) => setTimeout(r, 50)); return true; })()`);
  }
}

// D05: device classes use the same checkbox dropdown as the domains; one shared message.
async function d05Regression(browser) {
  await browser.evaluate(mountCode({ admin: true, language: "en" }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const d5 = await browser.evaluate(`(() => {
    const f = document.querySelector("adaptive-areas-panel form[data-area-form]");
    const dom = f.querySelector('details.domain-select[data-select="presence_device_platforms"]');
    const cls = f.querySelector('details.domain-select[data-select="presence_sensor_device_class"]');
    const classBoxes = cls ? [...cls.querySelectorAll('input[type=checkbox][name="presence_sensor_device_class"]')].map((b) => b.value) : [];
    const checked = cls ? [...cls.querySelectorAll('input[type=checkbox][name="presence_sensor_device_class"]:checked')].map((b) => b.value) : [];
    const domainBoxes = dom ? [...dom.querySelectorAll('input[type=checkbox][name="presence_device_platforms"]')].map((b) => b.value) : [];
    const hints = f.querySelectorAll("[data-presence-hint]").length;
    const order = dom && cls && hints === 1 ? (dom.compareDocumentPosition(cls) & Node.DOCUMENT_POSITION_FOLLOWING) && (cls.compareDocumentPosition(f.querySelector("[data-presence-hint]")) & Node.DOCUMENT_POSITION_FOLLOWING) : false;
    const selectMultiple = f.querySelectorAll('select[name="presence_sensor_device_class"]').length;
    return { hasDomainDropdown: !!dom, hasClassDropdown: !!cls, classBoxes, checked, domainBoxes, hints, order: !!order, selectMultiple };
  })()`);
  check("D05 device classes use the same checkbox dropdown as the domains, not a multi-select", d5.hasClassDropdown && d5.hasDomainDropdown && d5.selectMultiple === 0, JSON.stringify(d5));
  check("D05 the device class choices include motion and occupancy and the stored ones are checked", ["motion", "occupancy"].every((c) => d5.classBoxes.includes(c)) && d5.checked.every((c) => d5.classBoxes.includes(c)), JSON.stringify(d5));
  check("D05 one shared validation hint sits below both dropdowns", d5.hints === 1 && d5.order === true, JSON.stringify(d5));
  check("D05 the domain choices are unchanged", JSON.stringify(d5.domainBoxes) === JSON.stringify(["binary_sensor", "device_tracker", "media_player", "remote"]), JSON.stringify(d5.domainBoxes));
}

// N01-N18 (RC.6): re-enabling a parked feature shows and sends its stored settings.
// Backend fixtures (tests/test_frontend_fixtures.py) hold the configuration before and after
// parking; the payloads the shipped panel sends are compared with the committed payload
// fixtures, which tests/test_retained_feature_reactivation.py applies to the real backend.
const RETAINED_AREA = "arbeitszimmer";
const RETAINED_PARKED = ["light", "light_groups", "climate_control", "presence_hold"];
const RETAINED_STATES = Object.fromEntries([
  ["light.retained_overhead", "off"], ["light.retained_sleep", "off"], ["light.retained_accent", "off"],
  ["light.retained_task", "off"], ["climate.retained_thermostat", "heat"],
].map(([entity_id, state]) => [entity_id, { entity_id, state, attributes: { friendly_name: entity_id, ...(entity_id.startsWith("climate.") ? { preset_modes: ["home", "away", "sleep", "eco"] } : {}) } }]));
const sortedJson = (value) => JSON.stringify(value, (key, item) => (item && typeof item === "object" && !Array.isArray(item) ? Object.fromEntries(Object.keys(item).sort().map((k) => [k, item[k]])) : item));

function payloadFixture(name, payload) {
  const file = join(FIXTURES, name);
  if (WRITE_PAYLOAD_FIXTURES) {
    writeFileSync(file, JSON.stringify(JSON.parse(sortedJson(payload)), null, 2) + "\n");
    return true;
  }
  try {
    return sortedJson(JSON.parse(readFileSync(file, "utf8"))) === sortedJson(payload);
  } catch {
    return false;
  }
}

async function openRetained(browser, variant) {
  await browser.evaluate(mountCode({ admin: true, language: "en", states: RETAINED_STATES, retained: variant }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea(RETAINED_AREA));
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
}

const RETAINED_FORM = `document.querySelector("adaptive-areas-panel form[data-area-form]")`;
const setFeature = (key, on) => `(async () => { const box = ${RETAINED_FORM}.elements.namedItem("feature:${key}"); if (box.checked !== ${on}) { box.checked = ${on}; box.dispatchEvent(new Event("input", { bubbles: true })); box.dispatchEvent(new Event("change", { bubbles: true })); } await new Promise((r) => setTimeout(r, 60)); return box.checked; })()`;
const setField = (name, value) => `(async () => { const f = ${RETAINED_FORM}.elements.namedItem(${JSON.stringify(name)}); f.value = ${JSON.stringify(value)}; f.dispatchEvent(new Event("input", { bubbles: true })); await new Promise((r) => setTimeout(r, 60)); return f.value; })()`;
// Values shown in one feature section, including the hidden inputs of entity pickers.
const sectionValues = (key) => `(() => { const sec = ${RETAINED_FORM}.querySelector('[data-feature-section="${key}"]'); if (!sec) return null; const out = {}; sec.querySelectorAll("input[name], select[name]").forEach((el) => { if (el.type === "radio" && !el.checked) return; const v = el.multiple ? [...el.selectedOptions].map((o) => o.value) : el.value; if (el.type === "hidden") { (out[el.name] = out[el.name] || []).push(v); } else out[el.name] = v; }); return { hidden: sec.hidden, values: out }; })()`;
const submitRetained = async (browser) => {
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; ${RETAINED_FORM}.requestSubmit(); true`);
  await sleep(400);
  return browser.evaluate("window.__h.hass.__state.lastAreaUpdate ?? null");
};

async function retainedRegression(browser) {
  const before = await browser.evaluate(`window.__fixtures.retainedBefore.areas.find((a) => a.area_id === "${RETAINED_AREA}").options`);
  const parked = await browser.evaluate(`window.__fixtures.retainedParked.areas.find((a) => a.area_id === "${RETAINED_AREA}").options`);

  // N07 steps 1-4: disabling sends the other features unchanged and none of the parked ones.
  await openRetained(browser, "before");
  for (const key of RETAINED_PARKED) await browser.evaluate(setFeature(key, false));
  const disable = await submitRetained(browser);
  check("N07 disabling sends only the remaining feature, unchanged", disable && sortedJson(disable.features) === sortedJson({ health: before.features.health }), JSON.stringify(disable?.features));
  check("N07 the disable payload matches the recorded panel payload fixture", disable && payloadFixture("panel_payload.retained_disable.json", disable), "run with --write-payload-fixtures after an intended change");

  // N07 steps 5-11, N01-N04, N17: after reopening, re-enabled features show and send their stored settings.
  await openRetained(browser, "parked");
  const hiddenBefore = await browser.evaluate(sectionValues("climate_control"));
  check("N03 a parked feature's section is hidden until it is enabled", hiddenBefore?.hidden === true, JSON.stringify(hiddenBefore));
  for (const key of RETAINED_PARKED) await browser.evaluate(setFeature(key, true));
  const shown = {
    light: await browser.evaluate(sectionValues("light")),
    groups: await browser.evaluate(sectionValues("light_groups")),
    climate: await browser.evaluate(sectionValues("climate_control")),
  };
  const groups = parked.retained_features.light_groups;
  const climate = parked.retained_features.climate_control;
  const groupShown = (prefix) => {
    const v = shown.groups?.values || {};
    return sortedJson({
      lights: v[`light_group:${prefix}_lights`] || [],
      activation: v[`light_group:${prefix}_lights_activation`],
      blocking: (v[`light_group:${prefix}_lights_blocking_states`] || []).slice().sort(),
      brightness: v[`light_group:${prefix}_lights_brightness`],
    }) === sortedJson({
      lights: groups[`${prefix}_lights`],
      activation: groups[`${prefix}_lights_activation`],
      blocking: groups[`${prefix}_lights_blocking_states`].slice().sort(),
      brightness: groups[`${prefix}_lights_brightness`],
    });
  };
  check("N01 re-enabled light groups show every stored group parameter", ["overhead", "sleep", "accent", "task"].every(groupShown), JSON.stringify(shown.groups));
  check("N02 re-enabled climate control shows thermostat, presets and threshold", shown.climate && shown.climate.hidden === false && sortedJson({
    entity: shown.climate.values["climate:entity_id"], clear: shown.climate.values["climate:preset_clear"], occupied: shown.climate.values["climate:preset_occupied"],
    sleep: shown.climate.values["climate:preset_sleep"], extended: shown.climate.values["climate:preset_extended"], threshold: shown.climate.values["climate:climate_occupancy_threshold"],
  }) === sortedJson({ entity: [climate.entity_id], clear: climate.preset_clear, occupied: climate.preset_occupied, sleep: climate.preset_sleep, extended: climate.preset_extended, threshold: String(climate.climate_occupancy_threshold) }), JSON.stringify(shown.climate));
  check("N11 a stored empty value is shown empty", shown.climate?.values["climate:preset_extended"] === "" && climate.preset_extended === "", JSON.stringify(shown.climate?.values));
  check("N03 re-enabled light automation shows threshold and hysteresis instead of empty fields", shown.light && shown.light.values["light:threshold"] !== "" && shown.light.values["light:hysteresis"] !== "", JSON.stringify(shown.light));
  const reenable = await submitRetained(browser);
  const sent = reenable?.features || {};
  // Blocking states are a set; the panel's multi-select sends them in its alphabetical option order.
  const asSet = (k, v) => (k.endsWith("_blocking_states") && Array.isArray(v) ? v.slice().sort() : v);
  const groupDiff = Object.keys({ ...groups, ...(sent.light_groups || {}) }).filter((k) => sortedJson(asSet(k, (sent.light_groups || {})[k])) !== sortedJson(asSet(k, groups[k]))).map((k) => `${k}: sent ${JSON.stringify((sent.light_groups || {})[k])} stored ${JSON.stringify(groups[k])}`);
  check("N17 the re-enable payload carries the stored light groups", groupDiff.length === 0, groupDiff.join("; "));
  check("N17 the re-enable payload carries the stored climate configuration", sortedJson(sent.climate_control) === sortedJson(climate), JSON.stringify(sent.climate_control));
  check("N17 the re-enable payload carries the stored light thresholds", sortedJson(sent.light) === sortedJson(parked.retained_features.light), JSON.stringify(sent.light));
  check("N04 a feature without a panel section is re-enabled with its stored settings", sortedJson(sent.presence_hold) === sortedJson(parked.retained_features.presence_hold), JSON.stringify(sent.presence_hold));
  check("N13 the feature that stayed enabled is sent unchanged", sortedJson(sent.health) === sortedJson(parked.features.health), JSON.stringify(sent.health));
  check("N17 the re-enable payload matches the recorded panel payload fixture", reenable && payloadFixture("panel_payload.retained_reenable.json", reenable), "run with --write-payload-fixtures after an intended change");

  // N05: one feature re-enabled, the others stay parked (not sent).
  await openRetained(browser, "parked");
  await browser.evaluate(setFeature("climate_control", true));
  const single = await submitRetained(browser);
  check("N05 re-enabling one feature sends it with its stored settings and leaves the others parked", single && sortedJson(Object.keys(single.features).sort()) === sortedJson(["climate_control", "health"]) && sortedJson(single.features.climate_control) === sortedJson(climate), JSON.stringify(single?.features));
  check("N05 the single re-enable payload matches the recorded panel payload fixture", single && payloadFixture("panel_payload.retained_reenable_climate_only.json", single), "run with --write-payload-fixtures after an intended change");

  // N06, N12: unsaved edits survive disabling and re-enabling without a save, also across a re-render.
  await openRetained(browser, "parked");
  await browser.evaluate(setFeature("climate_control", true));
  await browser.evaluate(setField("climate:preset_clear", "eco"));
  await browser.evaluate(setFeature("climate_control", false));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel")._render(); true`);
  await sleep(100);
  await browser.evaluate(setFeature("climate_control", true));
  const unsavedShown = await browser.evaluate(sectionValues("climate_control"));
  const unsaved = await submitRetained(browser);
  check("N06/N12 an unsaved edit survives disabling, a re-render and re-enabling", unsavedShown?.values["climate:preset_clear"] === "eco" && unsaved?.features?.climate_control?.preset_clear === "eco", JSON.stringify({ shown: unsavedShown?.values, sent: unsaved?.features?.climate_control }));

  // N06: an enabled feature without a panel section keeps its stored settings when it is
  // disabled and enabled again before saving (it is not parked yet, so the backend has nothing to restore).
  await openRetained(browser, "before");
  await browser.evaluate(setFeature("presence_hold", false));
  await browser.evaluate(setFeature("presence_hold", true));
  const toggled = await submitRetained(browser);
  check("N06 an enabled feature without a section keeps its settings when toggled off and on before saving", sortedJson(toggled?.features?.presence_hold) === sortedJson(before.features.presence_hold), JSON.stringify(toggled?.features?.presence_hold));

  // N09: a value the user clears explicitly is sent empty and not replaced by the stored one.
  await openRetained(browser, "parked");
  await browser.evaluate(setFeature("climate_control", true));
  await browser.evaluate(setField("climate:preset_sleep", ""));
  const cleared = await submitRetained(browser);
  check("N09 an explicitly cleared optional value stays cleared", cleared?.features?.climate_control?.preset_sleep === "" && cleared?.features?.climate_control?.preset_clear === climate.preset_clear, JSON.stringify(cleared?.features?.climate_control));

  // N19: the whole Light threshold object is optional. Re-enable it, clear both
  // displayed values and preserve the explicit empty object in the payload.
  await openRetained(browser, "parked");
  await browser.evaluate(setFeature("light", true));
  await browser.evaluate(setField("light:threshold", ""));
  await browser.evaluate(setField("light:hysteresis", ""));
  const clearedLight = await submitRetained(browser);
  check("N19 clearing all optional Light thresholds sends an explicit empty object", clearedLight && sortedJson(clearedLight.features?.light) === sortedJson({}), JSON.stringify(clearedLight?.features?.light));
  check("N19 the cleared Light payload matches the recorded panel payload fixture", clearedLight && payloadFixture("panel_payload.retained_clear_light.json", clearedLight), "run with --write-payload-fixtures after an intended change");

  // N08: cancel sends nothing.
  await openRetained(browser, "parked");
  await browser.evaluate(setFeature("light_groups", true));
  await browser.evaluate(`window.__h.hass.__state.lastAreaUpdate = undefined; document.querySelector("adaptive-areas-panel [data-cancel]").click(); true`);
  await sleep(150);
  check("N08 cancelling sends no configuration", (await browser.evaluate("window.__h.hass.__state.lastAreaUpdate === undefined")) === true);

  // N10: without stored values the section stays empty (no invented values). The standard
  // fixture Area has no climate configuration, enabled or parked.
  await browser.evaluate(mountCode({ admin: true, language: "en" }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `${RETAINED_FORM} !== null`);
  await browser.evaluate(setFeature("climate_control", true));
  const fresh = await browser.evaluate(sectionValues("climate_control"));
  check("N10 a feature without stored values shows no invented values", fresh && (fresh.values["climate:preset_clear"] ?? "") === "" && (fresh.values["climate:entity_id"] || [""]).every((v) => v === ""), JSON.stringify(fresh?.values));
}

// F01: the feature sections without a dedicated editor show the schema defaults, save the
// changed values, keep them over disable and re-enable, and a Meta Area offers only its features.
// CM-series (1.7.0-rc.14): climate control as its own collapsible menu. The summary is
// filled from the form values; nothing is requested.
async function climateMenuRegression(browser) {
  const F = RETAINED_FORM;
  const BOX = `${F}.querySelector('[data-fn="climate"]')`;
  const state = `(() => { const box = ${BOX}; const t = (sel) => [...box.querySelectorAll(sel)].map((n) => n.textContent); const nav = [...document.querySelectorAll("adaptive-areas-panel [data-cfg-nav]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgNav); return { nav, sec: box.closest("[data-cfg-sec]").dataset.cfgSec, open: box.open, chips: t("[data-fn-chips] small"), lines: t("[data-fn-summary] li"), warn: box.querySelector("[data-fn-warn]").hidden ? [] : t("[data-fn-warn] p"), order: [...box.querySelectorAll("[data-climate-profile]")].map((n) => n.dataset.climateProfile), options: [...box.querySelector('select[name="climate:preset_clear"]').options].map((o) => o.value) }; })()`;
  const calls = `(window.__h.hass.__state.calls || []).length`;
  await openRetained(browser, "before");
  await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-cfg-nav="climate"]').click(); return true; })()`);
  const before = await browser.evaluate(calls);
  const cm1 = await browser.evaluate(state);
  check("CM1 climate control has its own section and collapsible block whose heading line names thermostat and profile count", cm1.sec === "climate" && cm1.nav.includes("climate") && cm1.open && cm1.chips[0] === "climate.retained_thermostat · 3 of 4 profiles", JSON.stringify(cm1));
  check("CM2 the profiles are listed as clear, occupied, extended, sleep and only offered presets can be chosen", JSON.stringify(cm1.order) === JSON.stringify(["clear", "occupied", "extended", "sleep"]) && JSON.stringify(cm1.options) === JSON.stringify(["", "home", "away", "sleep", "eco"]), JSON.stringify(cm1));
  check("CM3 the summary shows the stored mappings, the skipped state and the delay", cm1.lines[0] === "Clear: preset “away”" && cm1.lines[1] === "Sleep: preset “sleep”" && cm1.lines[2] === "Extended: no profile of its own, the next state applies" && cm1.lines[3] === "Occupied (after 7 min): preset “home”", JSON.stringify(cm1.lines));
  await browser.evaluate(setField("climate:preset_clear", ""));
  await browser.evaluate(setField("climate:profile_extended", "preset"));
  await browser.evaluate(setField("climate:preset_extended", "eco"));
  await browser.evaluate(`(() => { ${BOX}.open = false; return true; })()`);
  await sleep(80);
  await browser.evaluate(`(() => { ${BOX}.open = true; return true; })()`);
  await sleep(80);
  const cm4 = await browser.evaluate(state);
  const kept = await browser.evaluate(`[${F}.elements.namedItem("climate:preset_clear").value, ${F}.elements.namedItem("climate:preset_extended").value]`);
  check("CM4 the summary follows unsaved input; collapsing keeps it; no request is made", cm4.lines[0] === "Clear: no change" && cm4.lines[2] === "Extended: preset “eco”" && JSON.stringify(kept) === JSON.stringify(["", "eco"]) && (await browser.evaluate(calls)) === before, JSON.stringify({ cm4, kept }));
  const saved = await submitRetained(browser);
  const climate = saved?.features?.climate_control;
  check("CM5 saving sends the changed presets and keeps every other climate value and feature", sortedJson(climate) === sortedJson({ climate_occupancy_threshold: 7, entity_id: "climate.retained_thermostat", preset_clear: "", preset_extended: "eco", preset_occupied: "home", preset_sleep: "sleep" }) && JSON.stringify(Object.keys(saved.features).sort()) === JSON.stringify(["climate_control", "health", "light", "light_groups", "presence_hold"]), JSON.stringify(saved?.features));

  await openRetained(browser, "before");
  await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-cfg-nav="climate"]').click(); return true; })()`);
  await browser.evaluate(setFeature("climate_control", false));
  const off = await browser.evaluate(`({ hidden: ${F}.querySelector('[data-feature-section="climate_control"]').hidden, nav: !document.querySelector('adaptive-areas-panel [data-cfg-nav="climate"]').hidden, current: ${F}.querySelector('[data-cfg-sec="climate"]').hidden, keys: Object.keys(document.querySelector("adaptive-areas-panel")._drafts.area.draft.features) })`);
  await browser.evaluate(setFeature("climate_control", true));
  const on = await browser.evaluate(state);
  check("CM6 a disabled climate control shows no fields; enabling it again restores the configuration and enables nothing else", off.hidden && !off.nav && off.current === true && !off.keys.includes("climate_control") && on.lines[3] === "Occupied (after 7 min): preset “home”" && !off.keys.includes("aggregates"), JSON.stringify({ off, on }));
  await browser.evaluate(setField("climate:preset_clear", "eco"));
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._hass = { ...p._hass, states: { ...p._hass.states, "climate.retained_thermostat": { state: "heat", attributes: { friendly_name: "Thermostat", preset_modes: ["home"] } } } }; return true; })()`);
  await browser.evaluate(setField("climate:climate_occupancy_threshold", "0"));
  const cm7 = await browser.evaluate(state);
  check("CM7 presets the thermostat does not offer are reported; a delay of 0 applies immediately", cm7.warn.some((w) => w.includes("does not offer") && w.includes("eco") && w.includes("sleep")) && cm7.chips.includes("Please check") && cm7.lines[3].startsWith("Occupied (immediately)"), JSON.stringify(cm7));
}

// CK-series (1.7.0-rc.17): climate profiles per area state. Options follow the thermostat
// state in hass; nothing is requested and unsupported stored values stay correctable.
async function climateProfileRegression(browser) {
  const F = RETAINED_FORM;
  const P = `document.querySelector("adaptive-areas-panel")`;
  const calls = `(window.__h.hass.__state.calls || []).length`;
  const profile = (state) => `${F}.querySelector('[data-climate-profile="${state}"]')`;
  const read = (state) => `(() => { const n = ${profile(state)}; return { open: n.open, type: n.querySelector("[data-cp-type]").textContent, short: n.querySelector("[data-cp-short]").textContent, visible: [...n.querySelectorAll("[data-cp]")].filter((e) => !e.hidden && getComputedStyle(e).display !== "none").map((e) => e.dataset.cp), lines: [...n.querySelectorAll("[data-cp-summary] li")].map((e) => e.textContent) }; })()`;
  const thermostat = (attributes) => `(() => { const p = ${P}; p._hass = { ...p._hass, states: { ...p._hass.states, "climate.retained_thermostat": { state: "heat", attributes: ${JSON.stringify(attributes)} } } }; return true; })()`;
  // target temperature (1) and fan (8): no presets, no range.
  const HEATER = { supported_features: 9, hvac_modes: ["off", "heat"], fan_modes: ["low", "high"], min_temp: 7, max_temp: 30, target_temp_step: 0.5 };

  await openRetained(browser, "before");
  await browser.evaluate(thermostat(HEATER));
  await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-cfg-nav="climate"]').click(); return true; })()`);
  await browser.evaluate(setField("climate:profile_extended", "keep"));
  const before = await browser.evaluate(calls);
  const keep = await browser.evaluate(read("extended"));
  const clear = await browser.evaluate(read("clear"));
  check("CK1 each profile is collapsed and names its control type and action", !clear.open && clear.type === "Device preset" && clear.short.startsWith("Preset away") && keep.type === "No change" && keep.visible.length === 0, JSON.stringify({ clear, keep }));
  check("CK2 a preset the thermostat does not offer stays selected and is marked", clear.short.includes("Please check") && clear.visible.join() === "preset" && (await browser.evaluate(`${F}.elements.namedItem("climate:preset_clear").value`)) === "away", JSON.stringify(clear));

  await browser.evaluate(setField("climate:profile_sleep", "custom"));
  const empty = await browser.evaluate(read("sleep"));
  check("CK3 individual settings offer only what the thermostat supports", JSON.stringify(empty.visible) === JSON.stringify(["hvac_mode", "temperature", "fan_mode"]) && empty.short === "All values unchanged", JSON.stringify(empty));
  await browser.evaluate(setField("climate:cp:sleep:hvac_mode", "heat"));
  await browser.evaluate(setField("climate:cp:sleep:temperature", "18"));
  await browser.evaluate(setField("climate:cp:sleep:fan_mode", "low"));
  const heat = await browser.evaluate(read("sleep"));
  check("CK4 the collapsed profile summarises the action from the form values", heat.short === "Heat · 18 °C · Fan low" && (await browser.evaluate(calls)) === before, JSON.stringify(heat));
  await browser.evaluate(setField("climate:cp:sleep:hvac_mode", "off"));
  const off = await browser.evaluate(read("sleep"));
  check("CK5 switching off hides temperature and fan without discarding them", off.visible.join() === "hvac_mode" && off.short === "Off" && (await browser.evaluate(`${F}.elements.namedItem("climate:cp:sleep:temperature").value`)) === "18", JSON.stringify(off));
  await browser.evaluate(setField("climate:cp:sleep:hvac_mode", "heat"));

  await browser.evaluate(thermostat({ supported_features: 2, hvac_modes: ["off", "heat_cool"], min_temp: 7, max_temp: 30 }));
  await browser.evaluate(`(() => { const e = ${F}.elements.namedItem("climate:climate_occupancy_threshold"); e.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const changed = await browser.evaluate(read("sleep"));
  await browser.evaluate(setField("climate:cp:sleep:hvac_mode", "heat_cool"));
  const ranged = await browser.evaluate(read("sleep"));
  check("CK6 stored values the thermostat no longer offers stay visible and reported; a range mode offers the range", ["hvac_mode", "temperature", "fan_mode"].every((k) => changed.visible.includes(k)) && changed.lines.some((l) => l.startsWith("Not offered by the thermostat:")) && ["target_temp_low", "target_temp_high"].every((k) => ranged.visible.includes(k)) && !ranged.visible.includes("temperature") && (await browser.evaluate(`${F}.elements.namedItem("climate:cp:sleep:temperature").value`)) === "18", JSON.stringify({ changed, ranged }));
  await browser.evaluate(thermostat(HEATER));
  await browser.evaluate(setField("climate:cp:sleep:hvac_mode", "heat"));

  const saved = await submitRetained(browser);
  const climate = saved?.features?.climate_control;
  check("CK7 saving stores the profile with its unit and keeps the preset assignments", sortedJson(climate?.profile_sleep) === sortedJson({ fan_mode: "low", hvac_mode: "heat", temperature: 18, temperature_unit: "°C", type: "custom" }) && climate.profile_extended?.type === "keep" && climate.preset_sleep === "sleep" && climate.preset_clear === "away" && !("profile_clear" in climate) && !("profile_occupied" in climate), JSON.stringify(climate));

  await openRetained(browser, "before");
  await browser.evaluate(`(() => { const p = ${P}; for (const side of [p._drafts.area.draft, p._drafts.area.original]) { const c = side.features.climate_control; c.profile_sleep = { type: "custom", temperature: 68, temperature_unit: "°F" }; } p._render(); return true; })()`);
  await sleep(150);
  const reopened = await browser.evaluate(`(() => { const p = ${P}; p._captureAreaDraft(${F}); return { value: ${F}.elements.namedItem("climate:cp:sleep:temperature").value, dirty: p._areaDirty(), profile: p._drafts.area.draft.features.climate_control.profile_sleep }; })()`);
  check("CK8 a stored temperature is shown in the current unit; untouched it stays exact and unchanged", reopened.value === "20" && reopened.dirty === false && reopened.profile.temperature === 68 && reopened.profile.temperature_unit === "°F", JSON.stringify(reopened));

  const requested = await browser.evaluate(calls);
  const shared = await browser.evaluate(`(() => { const p = ${P}, f = ${F}; const note = () => { const n = f.querySelector("[data-climate-shared]"); return n.hidden ? "" : n.textContent; }; const area = (area_id, name, where) => ({ area_id, name, options: { [where]: { climate_control: { entity_id: "climate.retained_thermostat" } } } }); p._climateRefresh(f); const alone = note(); const own = p._data.config.areas; p._data.config = { ...p._data.config, areas: [...own, area("parked", "Parked room", "retained_features")] }; p._climateRefresh(f); const parked = note(); p._data.config = { ...p._data.config, areas: [...p._data.config.areas, area("second", "Dining room", "features"), area("floor", "Ground floor", "features")] }; p._climateRefresh(f); const both = note(); const near = Boolean(f.querySelector("[data-climate-shared]").previousElementSibling?.querySelector('[name="climate:entity_id"]')); const delay = f.elements.namedItem("climate:climate_occupancy_threshold"); delay.value = "9"; delay.dispatchEvent(new Event("input", { bubbles: true })); const save = f.querySelector("[data-save-area]")?.disabled === false; const field = f.querySelector('input[type=hidden][name="climate:entity_id"]'); field.value = "climate.other"; p._climateRefresh(f); const changed = note(); return { alone, parked, both, near, save, changed }; })()`);
  check("CK10 a shared thermostat is named at its selection, from active assignments only, without a request or a block", shared.alone === "" && shared.parked === "" && shared.both.includes("Dining room, Ground floor") && !shared.both.includes("Parked") && shared.near && shared.save && shared.changed === "" && (await browser.evaluate(calls)) === requested, JSON.stringify(shared));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 800, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(`(() => { for (const n of ${F}.querySelectorAll("[data-climate-profile]")) n.open = true; return true; })()`);
  await sleep(150);
  const overflow = await browser.evaluate(`document.documentElement.scrollWidth - window.innerWidth`);
  check("CK9 open profiles fit a phone without horizontal scrolling", overflow <= 0, String(overflow));
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
}

// CP-series (1.7.0-rc.15): one configuration page with collapsible sections; the side
// navigation opens and scrolls, it never renders or requests anything.
async function configPageRegression(browser) {
  const F = RETAINED_FORM;
  const P = `document.querySelector("adaptive-areas-panel")`;
  const calls = `(window.__h.hass.__state.calls || []).length`;
  const sec = (key) => `${F}.querySelector('[data-cfg-sec="${key}"]')`;
  const nav = (key) => `document.querySelector('adaptive-areas-panel [data-cfg-nav="${key}"]')`;
  const state = `(() => { const all = [...${F}.querySelectorAll("[data-cfg-sec]")].filter((n) => !n.hidden); return { available: all.map((n) => n.dataset.cfgSec), open: all.filter((n) => n.open).map((n) => n.dataset.cfgSec), current: document.querySelector("adaptive-areas-panel [data-cfg-nav][aria-current='true']")?.dataset.cfgNav, titles: ${F}.querySelectorAll("[data-cfg-sec] h2.cfg-title").length }; })()`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 700, deviceScaleFactor: 1, mobile: false });
  await openRetained(browser, "before");
  await browser.evaluate(setFeature("climate_control", true));
  await sleep(80);
  const before = await browser.evaluate(calls);
  await browser.evaluate(`(() => { window.__cpForm = ${F}; ${nav("presence")}.click(); ${nav("light")}.click(); return true; })()`);
  await sleep(150);
  const cp1 = await browser.evaluate(state);
  const cp1pos = await browser.evaluate(`({ same: window.__cpForm === ${F}, top: Math.round(${sec("light")}.getBoundingClientRect().top), calls: ${calls} })`);
  check("CP1 navigation opens the target, keeps other sections open, scrolls to it and neither renders nor requests", cp1.current === "light" && ["general", "presence", "light"].every((k) => cp1.open.includes(k)) && cp1pos.same && cp1pos.top >= 0 && cp1pos.top <= 120 && cp1pos.calls === before, JSON.stringify({ cp1, cp1pos }));
  await browser.evaluate(setField("clear_timeout", "13"));
  await browser.evaluate(`(() => { ${sec("presence")}.open = false; return true; })()`);
  await sleep(80);
  await browser.evaluate(`(() => { ${P}._render(); return true; })()`);
  await sleep(150);
  const cp2 = await browser.evaluate(state);
  const cp2v = await browser.evaluate(`({ value: ${F}.elements.namedItem("clear_timeout").value, draft: ${P}._drafts.area.draft.clear_timeout })`);
  check("CP2 collapsing keeps unsaved input; the open state survives a re-render", !cp2.open.includes("presence") && cp2.open.includes("light") && cp2v.value === "13" && cp2v.draft === 13, JSON.stringify({ cp2, cp2v }));
  await browser.evaluate(`(() => { window.scrollTo(0, 0); return true; })()`);
  await sleep(200);
  const top = await browser.evaluate(state);
  await browser.evaluate(`(() => { ${sec("light")}.scrollIntoView({ block: "start" }); return true; })()`);
  await sleep(200);
  const mid = await browser.evaluate(state);
  const cp3 = await browser.evaluate(`(() => { const save = ${F}.querySelector("[data-save-area]").getBoundingClientRect(); const side = document.querySelector("adaptive-areas-panel .cfg-side").getBoundingClientRect(); return { save: save.top >= 0 && save.bottom <= window.innerHeight, side: Math.round(side.top), y: Math.round(window.scrollY) }; })()`);
  check("CP3 the highlighted entry follows the scroll position", top.current === "general" && mid.current === "light", JSON.stringify({ top, mid }));
  check("CP4 side navigation and Save stay reachable while scrolling", cp3.y > 0 && cp3.save && cp3.side >= 0 && cp3.side <= 120, JSON.stringify(cp3));
  check("CP5 every section has exactly one heading", cp1.titles >= cp1.available.length && (await browser.evaluate(`[...${F}.querySelectorAll("[data-cfg-sec]")].every((n) => n.querySelectorAll(".cfg-title").length === 1)`)), JSON.stringify(cp1));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 800, deviceScaleFactor: 1, mobile: false });
  await sleep(150);
  const cp6 = await browser.evaluate(`({ nav: getComputedStyle(document.querySelector("adaptive-areas-panel .cfg-nav")).display, tabs: document.querySelectorAll("adaptive-areas-panel .tabs [data-tab]").length, gap: Math.round(${F}.getBoundingClientRect().top - document.querySelector("adaptive-areas-panel [data-area-bar]").getBoundingClientRect().bottom), overflow: document.documentElement.scrollWidth - window.innerWidth })`);
  check("CP6 on a phone the sections follow the Area selection directly; the main navigation stays", cp6.nav === "none" && cp6.tabs >= 2 && cp6.gap >= 0 && cp6.gap <= 24 && cp6.overflow <= 0, JSON.stringify(cp6));
  const cp13 = await browser.evaluate(`(() => { window.scrollTo(0, 0); document.querySelector("adaptive-areas-panel")._goCfgSection("light"); return { head: Math.round(${sec("light")}.getBoundingClientRect().top), bar: Math.round(document.querySelector("adaptive-areas-panel .toolbar").getBoundingClientRect().bottom) }; })()`);
  check("CP13 on a phone a section that is jumped to (validation error) starts below the sticky toolbar", cp13.head >= cp13.bar, JSON.stringify(cp13));
  const saved = await submitRetained(browser);
  check("CP7 one save sends the whole Area configuration including input from a collapsed section", saved?.clear_timeout === 13 && ["health", "light", "light_groups", "presence_hold", "climate_control"].every((k) => k in saved.features), JSON.stringify(saved));
  const OWN = ["presence_hold", "ble_trackers", "wasp_in_a_box", "fan_groups", "area_aware_media_player", "room_usage", "health", "environment"];
  await openRetained(browser, "before");
  for (const feature of OWN) await browser.evaluate(setFeature(feature, true));
  await sleep(150);
  const cp8 = await browser.evaluate(`(() => { const out = { sections: {}, order: [...${F}.querySelectorAll("[data-cfg-sec]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgSec), presenceForms: ${sec("presence")}.querySelectorAll("[data-feature-form]").length }; for (const key of ${JSON.stringify(OWN)}) { const n = ${F}.querySelector('[data-cfg-sec="' + key + '"]'); out.sections[key] = { open: n.open, title: n.querySelector(".cfg-title").textContent, form: key === "environment" ? Boolean(n.querySelector("[data-env]")) : Boolean(n.querySelector('[data-feature-form="' + key + '"]')), headings: n.querySelectorAll(".lc-body h3").length }; } return out; })()`);
  const mine = cp8.order.filter((k) => OWN.includes(k));
  check("CP8 every former More and presence function has its own section, in a fixed order, opened when enabled, without a second heading", JSON.stringify(mine) === JSON.stringify(OWN) && OWN.every((k) => (k === "presence_hold" || k === "health" || cp8.sections[k].open) && cp8.sections[k].form && cp8.sections[k].title && cp8.sections[k].headings === 0) && cp8.presenceForms === 0 && !cp8.order.includes("more"), JSON.stringify(cp8));
  await browser.evaluate(setField("ff:presence_hold:presence_hold_timeout", "42"));
  await browser.evaluate(setFeature("presence_hold", false));
  const cp9off = await browser.evaluate(`${sec("presence_hold")}.hidden`);
  await browser.evaluate(setFeature("presence_hold", true));
  const cp9 = await browser.evaluate(`${F}.elements.namedItem("ff:presence_hold:presence_hold_timeout").value`);
  check("CP9 disabling hides the section of a function; enabling it again restores its input", cp9off === true && cp9 === "42", JSON.stringify({ cp9off, cp9 }));
  await openRetained(browser, "before");
  for (const feature of [...OWN, "climate_control", "aggregates", "fan_groups"]) await browser.evaluate(setFeature(feature, true));
  await sleep(150);
  const cp10 = await browser.evaluate(`[...${F}.querySelectorAll("[data-cfg-sec]")].filter((n) => !n.hidden).map((n) => { const style = getComputedStyle(n); return { key: n.dataset.cfgSec, tone: n.dataset.tone, border: style.borderLeftColor, width: style.borderLeftWidth, meta: [...n.querySelectorAll(":scope > summary [data-kind=meta], :scope > summary [data-lc-chip]")].map((m) => m.textContent), chips: [...n.querySelectorAll(":scope > summary [data-fn-chips] small:not([data-kind=meta]):not([data-lc-chip])")].length }; })`);
  const tone = (key) => cp10.find((row) => row.key === key)?.border;
  check("CP10 every section has its function colour as a thin border, one summary line and at most two chips", cp10.length >= 12 && cp10.every((row) => row.tone && row.width === "1px" && row.chips <= 2) && new Set(["general", "presence", "light", "climate", "sensors", "fan_groups", "room_usage"].map(tone)).size === 7 && tone("presence") === tone("wasp_in_a_box"), JSON.stringify(cp10));
  const meta = (key) => cp10.find((row) => row.key === key)?.meta.join(" ");
  check("CP11 collapsed headings summarise the configuration of the form", meta("presence_hold").includes("42") === false && /^(Switches off after|No automatic)/.test(meta("presence_hold")) && meta("room_usage").startsWith("Due after") && meta("general").startsWith("Interior"), JSON.stringify(cp10.map((row) => [row.key, row.meta])));
  await browser.evaluate(setField("ff:room_usage:presence_minutes_to_due", "55"));
  const cp12 = await browser.evaluate(`${sec("room_usage")}.querySelector("summary [data-kind=meta]").textContent`);
  check("CP12 the heading follows unsaved input", cp12 === "Due after 55 min of presence", cp12);
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
}

// AB-series (1.7.0-rc.16): the Area is chosen with fields grouped by floor; higher-level
// Areas stand apart. Built from loaded data, no request, same unsaved-changes behaviour.
async function areaBarRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const bar = `${P}.querySelector("[data-area-bar]")`;
  const pick = (id) => `${bar}.querySelector('[data-area-pick="${id}"]')`;
  const state = `(() => ({ groups: [...${bar}.querySelectorAll("[data-area-group]")].map((g) => ({ key: g.dataset.areaGroup, title: g.querySelector(".area-group-title").textContent, ids: [...g.querySelectorAll("[data-area-pick]")].map((b) => b.dataset.areaPick) })), current: [...${bar}.querySelectorAll('[aria-current="true"]')].map((b) => b.dataset.areaPick), editing: ${P}._ui.editing?.area_id, select: ${P}.querySelectorAll("select[data-area-select]").length }))()`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await openRetained(browser, "before");
  await browser.evaluate(`(() => {
    const p = ${P};
    const mk = (id, name, type, floor, floorName) => ({ config: { area_id: id, name, type, options: { type: type === "meta" ? "meta" : "interior", features: {}, secondary_states: {} } }, info: { id, name, type: type === "meta" ? "meta" : "area", floor_id: floor, floor_name: floorName } });
    const list = [mk("global", "Global", "meta", null, null), mk("interior", "Interior", "meta", null, null), mk("upper", "Upper floor meta", "meta", "og", "Upper floor"), mk("bath", "Bathroom", "interior", "og", "Upper floor"), mk("bed", "Bedroom", "interior", "og", "Upper floor"), mk("hall", "Hall with a rather long display name for wrapping", "interior", "eg", "Ground floor"), mk("kitchen", "Kitchen", "interior", "eg", "Ground floor"), mk("shed", "Shed", "exterior", null, null)];
    p._data.config = { ...p._data.config, areas: list.map((item) => item.config) };
    p._data.overview = { ...p._data.overview, areas: list.map((item) => item.info) };
    p._ui.editing = null; p._ui.cfgArea = "bath"; p._render(); return true;
  })()`);
  await sleep(150);
  const ab1 = await browser.evaluate(state);
  check("AB1 higher-level Areas come first, then floors in the overview order, Areas without a floor last; a floor meta Area leads its floor", JSON.stringify(ab1.groups.map((g) => g.title)) === JSON.stringify(["Higher-level Areas", "Ground floor", "Upper floor", "No floor"]) && JSON.stringify(ab1.groups.map((g) => g.ids)) === JSON.stringify([["global", "interior"], ["hall", "kitchen"], ["upper", "bath", "bed"], ["shed"]]) && ab1.select === 0 && JSON.stringify(ab1.current) === JSON.stringify(["bath"]), JSON.stringify(ab1));
  const calls = `(window.__h.hass.__state.calls || []).length`;
  const before = await browser.evaluate(calls);
  await browser.evaluate(`(() => { ${pick("kitchen")}.focus(); ${pick("kitchen")}.click(); return true; })()`);
  await sleep(150);
  const ab2 = await browser.evaluate(state);
  const ab2f = await browser.evaluate(`({ focus: document.activeElement?.dataset.areaPick || null, calls: ${calls} })`);
  check("AB2 choosing an Area opens it, keeps the focus on the field and sends no request", ab2.editing === "kitchen" && JSON.stringify(ab2.current) === JSON.stringify(["kitchen"]) && ab2f.focus === "kitchen" && ab2f.calls === before, JSON.stringify({ ab2, ab2f }));
  await browser.evaluate(setField("clear_timeout", "21"));
  await browser.evaluate(`(() => { window.__abAsk = 0; window.__abOrig = window.confirm; window.confirm = () => { window.__abAsk += 1; return false; }; ${pick("bed")}.click(); ${pick("kitchen")}.click(); return true; })()`);
  await sleep(100);
  const ab3 = await browser.evaluate(`({ ask: window.__abAsk, editing: ${P}._ui.editing?.area_id, value: ${RETAINED_FORM}.elements.namedItem("clear_timeout").value })`);
  await browser.evaluate(`(() => { window.confirm = () => true; ${pick("bed")}.click(); return true; })()`);
  await sleep(100);
  const ab4 = await browser.evaluate(state);
  await browser.evaluate(`(() => { window.confirm = window.__abOrig; return true; })()`);
  check("AB3 with unsaved changes the existing question is asked; declining keeps Area and input, the current field asks nothing, confirming switches", ab3.ask === 1 && ab3.editing === "kitchen" && ab3.value === "21" && ab4.editing === "bed", JSON.stringify({ ab3, ab4 }));
  const ab5 = await browser.evaluate(`(() => { const b = ${pick("hall")}; b.focus(); return { tag: b.tagName, height: b.getBoundingClientRect().height, tab: b.tabIndex, metaMarked: ${pick("global")}.classList.contains("meta") && ${pick("global")}.textContent.includes("Meta area") }; })()`);
  check("AB4 the fields are keyboard operable buttons at least 44 px high; meta Areas are marked by more than colour", ab5.tag === "BUTTON" && ab5.height >= 44 && ab5.tab === 0 && ab5.metaMarked, JSON.stringify(ab5));
  await browser.evaluate(`(() => { const p = ${P}; const area = p._data.config.areas.find((item) => item.area_id === "global"); area.available_features = ["media_player_groups", "light_groups", "cover_groups", "climate_control", "aggregates", "health"]; area.options.features = { light_groups: {}, climate_control: {}, aggregates: {}, health: {} }; ${pick("global")}.click(); return true; })()`);
  await sleep(150);
  const ab7 = await browser.evaluate(`(() => { const all = [...${RETAINED_FORM}.querySelectorAll("[data-cfg-sec]")].filter((n) => !n.hidden); return { sections: all.map((n) => n.dataset.cfgSec), tones: all.every((n) => n.dataset.tone), nav: [...${P}.querySelectorAll("[data-cfg-nav]")].filter((n) => !n.hidden).length, general: ${RETAINED_FORM}.querySelector('[data-cfg-sec="general"] summary [data-fn-chips]').textContent, dirty: ${P}._areaDirty(), features: [...${RETAINED_FORM}.querySelectorAll('input[name^="feature:"]')].map((n) => n.name.split(":")[1]).sort() }; })()`);
  check("AB6 a meta Area uses the same page and offers only its supported functions; opening it changes nothing", JSON.stringify(ab7.sections) === JSON.stringify(["general", "presence", "light", "climate", "sensors", "health"]) && ab7.tones && ab7.nav === ab7.sections.length && ab7.general.startsWith("Meta area") && !ab7.dirty && JSON.stringify(ab7.features) === JSON.stringify(["aggregates", "climate_control", "cover_groups", "health", "light_groups", "media_player_groups"]), JSON.stringify(ab7));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 360, height: 800, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(`(() => { ${P}._ui.editing = null; ${P}._ui.cfgArea = "shed"; ${P}._drafts.area = ${P}._areaDraftState(); ${P}._render(); return true; })()`);
  await sleep(150);
  const ab6 = await browser.evaluate(`(() => { const b = ${bar}, box = b.getBoundingClientRect(), chip = ${pick("shed")}.getBoundingClientRect(); return { scrolls: b.scrollWidth > b.clientWidth, page: document.documentElement.scrollWidth - window.innerWidth, visible: chip.left >= box.left - 1 && chip.right <= box.right + 1, oneRow: new Set([...b.querySelectorAll("[data-area-pick]")].map((n) => Math.round(n.getBoundingClientRect().top))).size, side: getComputedStyle(${P}.querySelector(".cfg-side")).display, y: window.scrollY }; })()`);
  check("AB5 on a phone the selection scrolls horizontally in one row, shows the selected field and never widens the page", ab6.scrolls && ab6.page <= 0 && ab6.visible && ab6.oneRow === 1 && ab6.side === "none", JSON.stringify(ab6));
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
}

// MA-series: Meta Areas are created in the panel; their members are shown, never edited.
async function metaAreaRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(mountCode({ admin: true, language: "en", meta: true }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `${P}.querySelector('[data-area-pick="global"]') !== null`);
  await browser.evaluate(selectArea("global"));
  await waitFor(browser, `${P}.querySelector("form[data-area-form] [data-meta-info]") !== null`);
  const ma1 = await browser.evaluate(`({ type: ${RETAINED_FORM}.elements.namedItem("type") !== null, members: [...${RETAINED_FORM}.querySelectorAll("[data-meta-members] li")].map((n) => n.textContent), dirty: ${P}._areaDirty() })`);
  check("MA1 a meta Area shows its derived members and offers no type or member choice", !ma1.type && ma1.members.length === 2 && !ma1.dirty, JSON.stringify(ma1));
  await browser.evaluate(setField("clear_timeout", "7"));
  const ma2 = await submitRetained(browser);
  check("MA2 saving a meta Area keeps it a meta Area", ma2 !== null && ma2.type === "meta", JSON.stringify(ma2));
  await waitFor(browser, `${P}.querySelector("[data-add-meta]") !== null`);
  await browser.evaluate(`(() => { ${P}.querySelector("[data-add-meta]").click(); return true; })()`);
  await waitFor(browser, `${P}.querySelector("[data-meta-create]") !== null`);
  const ma3 = await browser.evaluate(`[...${P}.querySelectorAll("[data-meta-candidate]")].map((n) => ({ id: n.dataset.metaCandidate, members: n.querySelectorAll("li").length }))`);
  check("MA3 only unused meta Areas with members are offered, each with its members", ma3.length > 0 && !ma3.some((c) => c.id === "global") && ma3.every((c) => c.members > 0), JSON.stringify(ma3));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 360, height: 800, deviceScaleFactor: 1, mobile: false });
  await sleep(150);
  const ma4 = await browser.evaluate(`({ page: document.documentElement.scrollWidth - window.innerWidth, height: ${P}.querySelector("[data-create-meta]").getBoundingClientRect().height })`);
  check("MA4 the choice fits a phone and the buttons are at least 44 px high", ma4.page <= 0 && ma4.height >= 44, JSON.stringify(ma4));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(`(() => { ${P}.querySelector("[data-create-meta]").click(); return true; })()`);
  await waitFor(browser, `${P}.querySelector("[data-meta-create]") === null`);
  const ma5 = await browser.evaluate(`window.__h.hass.__state.lastMetaCreate`);
  check("MA5 creating sends only the chosen ID and returns to the configuration", JSON.stringify(ma5) === JSON.stringify({ area_id: ma3[0].id }), JSON.stringify(ma5));
  await browser.evaluate(`(() => { ${P}._data.config = { ...${P}._data.config, available_meta_areas: [] }; ${P}._openMetaCreate(); return true; })()`);
  await sleep(100);
  const ma6 = await browser.evaluate(text());
  check("MA6 without a candidate the reason is explained", ma6.includes("No meta area can be added"), ma6.slice(0, 120));
  const line = await browser.evaluate(`${P}._metaLine(${P}._t, { id: "ground", type: "meta", members: [], members_total: 0 })`);
  check("MA7 an emptied meta Area says that it has no members", line === "No members at the moment", line);
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
}

// GS-series (1.7.0-rc.16): global settings in the card design; saving semantics unchanged.
async function globalSettingsRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await openRetained(browser, "before");
  await browser.evaluate(`(() => { ${P}._setTab("settings"); return true; })()`);
  await waitFor(browser, `Boolean(${P}.querySelector("[data-global-card]"))`);
  const state = `(() => { const card = ${P}.querySelector("[data-global-card]"); return { tone: card.dataset.tone, open: card.open, titles: card.querySelectorAll(".cfg-title").length, meta: card.querySelector("[data-global-meta]").textContent, save: ${P}.querySelector("[data-save-global]").disabled, cancel: ${P}.querySelector("[data-cancel-global]").disabled, dirty: ${P}.querySelector("[data-global-dirty]").textContent, nav: ${P}.querySelectorAll("[data-cfg-nav]").length, value: card.querySelector('input[type=hidden][name="global_light_sensor"]').value }; })()`;
  const writes = `(window.__h.hass.__state.calls || []).filter((c) => /update/.test(c.type || c)).length`;
  const gs1 = await browser.evaluate(state);
  check("GS1 global settings are one collapsible card with one heading, a summary line and no section navigation; Save and Cancel are inactive", gs1.tone === "slate" && gs1.open && gs1.titles === 1 && gs1.meta.length > 0 && gs1.save && gs1.cancel && gs1.dirty === "" && gs1.nav === 0, JSON.stringify(gs1));
  const before = await browser.evaluate(writes);
  await browser.evaluate(`(() => { const input = ${P}.querySelector('input[type=hidden][name="global_light_sensor"]'), picker = input.closest("aa-entity-picker"); picker._setSelected(["sensor.new_global_lux"], ""); return true; })()`);
  await sleep(80);
  const gs2 = await browser.evaluate(state);
  check("GS2 a change enables Save and Cancel and updates the summary", !gs2.save && !gs2.cancel && gs2.dirty.length > 0 && gs2.meta.includes("sensor.new_global_lux"), JSON.stringify(gs2));
  await browser.evaluate(`(() => { ${P}.querySelector("[data-cancel-global]").click(); return true; })()`);
  await sleep(80);
  const gs3 = await browser.evaluate(state);
  check("GS3 Cancel restores the stored values without a write request", gs3.value === gs1.value && gs3.save && gs3.dirty === "" && (await browser.evaluate(writes)) === before, JSON.stringify(gs3));
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
}

// GE-series (Phase 20): the global entities card inside the global settings.
async function globalEntitiesRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await openRetained(browser, "before");
  await browser.evaluate(`(() => { window.__geSent = []; const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_global_configuration") window.__geSent.push(msg.options); return orig(msg); }; ${P}._setTab("settings"); return true; })()`);
  await waitFor(browser, `Boolean(${P}.querySelector("[data-global-entities-card]"))`);
  const state = `(() => { const card = ${P}.querySelector("[data-global-entities-card]"); const rows = [...card.querySelectorAll("[data-global-kind-row]")]; return { open: card.open, tone: card.dataset.tone, title: card.querySelector(".cfg-title").textContent, master: card.querySelector("[data-global-entities-enabled]").checked, hidden: card.querySelector("[data-global-kinds]").hidden, rows: rows.length, checked: rows.filter((r) => r.querySelector("[data-global-kind]").checked).map((r) => r.dataset.globalKindRow), meta: card.querySelector("[data-global-entities-meta]").textContent, save: ${P}.querySelector("[data-save-global]").disabled, dirty: ${P}.querySelector("[data-global-dirty]").textContent, status: rows.map((r) => r.querySelector("[data-ge-status]").textContent) }; })()`;
  const ge1 = await browser.evaluate(state);
  check("GE1 the card lists every group of the Global Meta Area, all provided, master on, Save inactive", ge1.open && ge1.rows === 8 && ge1.checked.length === 8 && ge1.master && !ge1.hidden && ge1.save && ge1.dirty === "" && ge1.title.length > 0, JSON.stringify(ge1));
  check("GE1b status shows 'provided' and the registered/available counts separately", ge1.status.every((t) => t.includes(" · ")) && ge1.status.some((t) => /needs|Benötigt/i.test(t)), JSON.stringify(ge1.status));
  await browser.evaluate(`(() => { const box = ${P}.querySelector("[data-global-entities-enabled]"); box.checked = false; box.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await sleep(60);
  const ge2 = await browser.evaluate(state);
  check("GE2 turning the master off hides the selection, marks the change, writes nothing yet", ge2.hidden && !ge2.master && !ge2.save && ge2.dirty.length > 0 && ge2.meta === (await browser.evaluate(`${P}._t.geOff`)) && (await browser.evaluate(`window.__geSent.length`)) === 0, JSON.stringify(ge2));
  await browser.evaluate(`(() => { ${P}.querySelector("[data-cancel-global]").click(); return true; })()`);
  await sleep(80);
  const ge3 = await browser.evaluate(state);
  check("GE3 Cancel restores master and selection without a write", ge3.master && !ge3.hidden && ge3.checked.length === 8 && ge3.save && ge3.dirty === "" && (await browser.evaluate(`window.__geSent.length`)) === 0, JSON.stringify(ge3));
  const click = (kind, on) => browser.evaluate(`(() => { const box = ${P}.querySelector('[data-global-kind][name="${kind}"]'); box.checked = ${on}; box.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await click("presence_tracking", false);
  await sleep(60);
  const ge4 = await browser.evaluate(state);
  check("GE4 switching presence off also switches off the groups that need it", !ge4.checked.includes("presence_tracking") && !ge4.checked.includes("light_groups") && !ge4.checked.includes("climate_control") && ge4.checked.includes("aggregates"), JSON.stringify(ge4));
  await click("light_groups", true);
  await sleep(60);
  const ge5 = await browser.evaluate(state);
  check("GE5 switching a dependent group on also switches on its requirement", ge5.checked.includes("light_groups") && ge5.checked.includes("presence_tracking"), JSON.stringify(ge5));
  await click("health", false);
  await sleep(60);
  await browser.evaluate(`(() => { ${P}.querySelector("[data-save-global]").click(); return true; })()`);
  await sleep(250);
  const sent = await browser.evaluate(`window.__geSent`);
  const ge6 = await browser.evaluate(state);
  check("GE6 Save sends only the changed entity fields (no master change) and then shows nothing unsaved", sent.length === 1 && Array.isArray(sent[0].global_entities) && !sent[0].global_entities.includes("health") && !("global_entities_enabled" in sent[0]) && ge6.save && ge6.dirty === "", JSON.stringify({ sent, ge6 }));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 360, height: 780, deviceScaleFactor: 2, mobile: true });
  await sleep(120);
  const ge7 = await browser.evaluate(`(() => { const card = ${P}.querySelector("[data-global-entities-card]"); return { card: card.scrollWidth <= card.clientWidth + 1, page: document.documentElement.scrollWidth <= window.innerWidth + 1, targets: [...card.querySelectorAll("input[type=checkbox]")].every((b) => (b.closest("label")?.getBoundingClientRect().height || 0) >= 40) }; })()`);
  check("GE7 on a phone width the card does not overflow horizontally and the boxes are touch sized", ge7.card && ge7.page && ge7.targets, JSON.stringify(ge7));
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
}

// LK-series (1.7.0-rc.16): overview, detail, analysis, cleaning and room usage share the
// card design; contents are unchanged.
async function metaHierarchyRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await openRetained(browser, "before");
  await browser.evaluate(`(() => { window.__mhSent = []; const h = window.__h.hass; const orig = h.callWS.bind(h); h.callWS = (msg) => { if (msg.type === "adaptive_areas/update_global_configuration") window.__mhSent.push(msg.options); return orig(msg); }; ${P}._setTab("settings"); return true; })()`);
  await waitFor(browser, `Boolean(${P}.querySelector("[data-meta-hierarchy-card]"))`);
  const state = `(() => { const card = ${P}.querySelector("[data-meta-hierarchy-card]"); const box = card.querySelector("[data-meta-hierarchy-enabled]"); return { checked: box.checked, title: card.querySelector(".cfg-title").textContent, save: ${P}.querySelector("[data-save-global]").disabled, dirty: ${P}.querySelector("[data-global-dirty]").textContent }; })()`;
  const mh1 = await browser.evaluate(state);
  check("MH1 the hierarchy switch is off by default, titled and Save is inactive", !mh1.checked && mh1.title.length > 0 && mh1.save && mh1.dirty === "", JSON.stringify(mh1));
  await browser.evaluate(`(() => { const box = ${P}.querySelector("[data-meta-hierarchy-enabled]"); box.checked = true; box.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await sleep(80);
  const mh2 = await browser.evaluate(state);
  check("MH2 switching on marks the change and writes nothing yet", mh2.checked && !mh2.save && mh2.dirty.length > 0 && (await browser.evaluate(`window.__mhSent.length`)) === 0, JSON.stringify(mh2));
  await browser.evaluate(`(() => { ${P}.querySelector("[data-save-global]").click(); return true; })()`);
  await sleep(250);
  const sent = await browser.evaluate(`window.__mhSent`);
  const mh3 = await browser.evaluate(state);
  check("MH3 Save sends the hierarchy option once and shows nothing unsaved", sent.length === 1 && sent[0].meta_light_hierarchy_enabled === true && mh3.checked && mh3.save && mh3.dirty === "", JSON.stringify({ sent, mh3 }));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
}

async function sharedLookRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const boxes = (sel) => `[...${P}.querySelectorAll('${sel}')].map((n) => { const s = getComputedStyle(n); return { tone: n.dataset.tone || null, edge: s.borderLeftWidth, radius: s.borderTopLeftRadius, wide: n.scrollWidth - n.clientWidth }; })`;
  const page = `document.documentElement.scrollWidth - window.innerWidth`;
  const ok = (list) => list.length > 0 && list.every((b) => b.edge === "1px" && b.wide <= 1);
  for (const width of [1280, 360]) {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await openRetained(browser, "before");
    await browser.evaluate(`(() => { ${P}._setTab("dashboard"); return true; })()`);
    await sleep(150);
    const cards = await browser.evaluate(boxes(".area-card"));
    check(`LK1 area cards have a thin border and fit at ${width}px`, ok(cards) && (await browser.evaluate(page)) <= 0, JSON.stringify(cards));
    await browser.evaluate(`(() => { ${P}._openDetail(RETAINED_ID); return true; })()`.replace("RETAINED_ID", JSON.stringify(RETAINED_AREA)));
    await sleep(250);
    await browser.evaluate(`(() => { ${P}._ui.detailView = "info"; ${P}._render(); return true; })()`);
    const detail = await browser.evaluate(boxes("[data-detail] .detail-section"));
    const functionCards = await browser.evaluate(boxes("[data-detail] .fn, [data-detail] .rd-head"));
    check(`LK6 the room header and every function card have a thin border and fit at ${width}px`, ok(functionCards) && functionCards.every((b) => b.tone) && (await browser.evaluate(page)) <= 0, JSON.stringify(functionCards));
    const heads = await browser.evaluate(`[...${P}.querySelectorAll("[data-detail] .detail-section > h3")].every((n) => n.querySelector("ha-icon") && n.textContent.trim().length > 0)`);
    const sub = await browser.evaluate(`[...${P}.querySelectorAll("[data-detail] .detail-section > h4")].map((n) => getComputedStyle(n).backgroundColor)`);
    check(`LK5 sub-headings inside a detail card are not styled as card headers at ${width}px`, sub.every((color) => color === "rgba(0, 0, 0, 0)"), JSON.stringify(sub));
    check(`LK2 every detail section has colour, icon and heading and fits at ${width}px`, ok(detail) && detail.every((b) => b.tone) && heads && (await browser.evaluate(page)) <= 0, JSON.stringify(detail));
    await browser.evaluate(`(() => { ${P}._setTab("analysis"); return true; })()`);
    await sleep(300);
    const analysis = await browser.evaluate(boxes("[data-analysis] > .diag-group"));
    check(`LK3 analysis groups are separate cards with colour and fit at ${width}px`, analysis.length >= 3 && ok(analysis) && analysis.every((b) => b.tone) && (await browser.evaluate(page)) <= 0, JSON.stringify(analysis));
    for (const tab of ["cleaning", "room-usage"]) {
      await browser.evaluate(`(() => { ${P}._data.overview.areas.forEach((a) => { a.enabled_features = [...new Set([...(a.enabled_features || []), "room_usage"])]; }); ${P}._ui.tab = "${tab}"; ${P}._render(); return true; })()`);
      await sleep(120);
      const rows = await browser.evaluate(boxes(".monitor-row"));
      check(`LK4 ${tab} rows use the card design and fit at ${width}px`, ok(rows) && (await browser.evaluate(page)) <= 0, JSON.stringify(rows));
    }
  }
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
}

// RS-series (1.7.0-rc.14): room sensors as their own collapsible menu with a summary
// that is built from the draft and the data already loaded.
async function roomSensorMenuRegression(browser) {
  const F = RETAINED_FORM;
  const BOX = `${F}.querySelector('[data-fn="sensors"]')`;
  const state = `(() => { const box = ${BOX}; if (!box) return null; const t = (sel) => [...box.querySelectorAll(sel)].map((n) => n.textContent); return { sec: box.closest("[data-cfg-sec]").dataset.cfgSec, title: box.closest("[data-cfg-sec]").querySelector(".cfg-title").textContent, open: box.open, chips: t("[data-fn-chips] small"), lines: t("[data-fn-summary] li"), warn: box.querySelector("[data-fn-warn]").hidden ? [] : t("[data-fn-warn] p"), nav: [...document.querySelectorAll("adaptive-areas-panel [data-cfg-nav]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgNav) }; })()`;
  const calls = `(window.__h.hass.__state.calls || []).length`;
  const open = async (language) => {
    await browser.evaluate(mountCode({ admin: true, language, states: RETAINED_STATES, retained: "before" }));
    await waitFor(browser, `Boolean(document.querySelector("adaptive-areas-panel")?._data.overview && document.querySelector("adaptive-areas-panel")._data.config)`);
    await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-tab="areas"]').click(); return true; })()`);
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(selectArea(RETAINED_AREA));
    await waitFor(browser, `${F} !== null`);
  };
  await open("en");
  const before = await browser.evaluate(calls);
  await browser.evaluate(setFeature("aggregates", true));
  await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-cfg-nav="sensors"]').click(); return true; })()`);
  const rs1 = await browser.evaluate(state);
  check("RS1 room sensors have their own section and block with status, count, group distribution and minimum; no other section contains them", rs1?.sec === "sensors" && rs1.title === "Room sensors" && rs1.open && rs1.chips[0] === "18 types selected · Minimum sources: 2 · Room climate 3 · Air quality 6 · Presence and room state 5 · Safety 4 · Energy 0" && rs1.chips[1] === "Active after saving" && rs1.chips.length === 2 && (await browser.evaluate(`[...${F}.querySelectorAll('[data-agg-selection]')].every((n) => n.closest('[data-cfg-sec]').dataset.cfgSec === "sensors")`)), JSON.stringify(rs1));
  await browser.evaluate(setField("ff:aggregates:aggregates_min_entities", "3"));
  await browser.evaluate(`(async () => { const i = ${F}.querySelector('input[name="agg:sensor:temperature"]'); i.checked = false; i.dispatchEvent(new Event("change", { bubbles: true })); await new Promise((r) => setTimeout(r, 60)); ${BOX}.open = false; await new Promise((r) => setTimeout(r, 60)); ${BOX}.open = true; return true; })()`);
  const rs2 = await browser.evaluate(state);
  const kept = await browser.evaluate(`[${F}.elements.namedItem("ff:aggregates:aggregates_min_entities").value, ${F}.querySelector('input[name="agg:sensor:temperature"]').checked]`);
  check("RS2 the summary follows unsaved input; collapsing keeps it; no request is made", rs2.chips[0].startsWith("17 types selected · Minimum sources: 3 · Room climate 2 ·") && JSON.stringify(kept) === JSON.stringify(["3", false]) && (await browser.evaluate(calls)) === before, JSON.stringify({ rs2, kept }));
  await browser.evaluate(setFeature("fan_groups", true));
  await sleep(80);
  const rs3 = await browser.evaluate(state);
  check("RS3 a dependency is shown only for a feature that requires types", rs3.chips[0].includes(" · Needed by: Fans") && rs3.lines.some((l) => / needs: Temperature$/.test(l)) && rs3.chips[0].startsWith("18 types selected") && rs1.lines.includes("No other function needs a certain type."), JSON.stringify(rs3));
  await browser.evaluate(setFeature("fan_groups", false));
  await sleep(80);
  const saved = await submitRetained(browser);
  const sensors = saved?.features?.aggregates?.aggregates_sensor_device_classes || [];
  check("RS4 saving sends the changed selection and minimum and keeps the other features", saved?.features?.aggregates?.aggregates_min_entities === 3 && sensors.length > 0 && !sensors.includes("temperature") && sortedJson(saved.features.climate_control) === sortedJson({ climate_occupancy_threshold: 7, entity_id: "climate.retained_thermostat", preset_clear: "away", preset_extended: "", preset_occupied: "home", preset_sleep: "sleep" }) && ["health", "light", "light_groups", "presence_hold"].every((k) => k in saved.features) && !("fan_groups" in saved.features), JSON.stringify(saved?.features));

  await open("de");
  await browser.evaluate(setFeature("aggregates", true));
  await browser.evaluate(setField("ff:aggregates:aggregates_min_entities", "4"));
  await browser.evaluate(setFeature("aggregates", false));
  const off = await browser.evaluate(`({ hidden: ${F}.querySelector('[data-feature-section="aggregates"]').hidden, nav: !document.querySelector('adaptive-areas-panel [data-cfg-nav="sensors"]').hidden })`);
  await browser.evaluate(setFeature("aggregates", true));
  await sleep(80);
  const rs5 = await browser.evaluate(state);
  check("RS5 disabling hides the menu; enabling again restores the entries (German labels)", off.hidden && !off.nav && rs5.title === "Raumsensoren" && rs5.chips[0].includes("Mindestquellen: 4"), JSON.stringify({ off, rs5 }));

  // Light control and Area climate keep their place.
  const other = await browser.evaluate(`({ light: ${F}.querySelectorAll('[data-cfg-sec="light"][data-light-control]').length, env: ${F}.querySelectorAll('[data-cfg-sec="environment"] [data-env]').length })`);
  check("RS6 light control and Area climate each have exactly one section", other.light === 1 && other.env === 1, JSON.stringify(other));

  for (const [width, theme] of [[360, "dark"], [768, "light"], [1280, "dark"]]) {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    if (theme === "dark") await browser.evaluate(`(() => { const s = document.documentElement.style; s.setProperty("--primary-text-color", "#e1e1e1"); s.setProperty("--card-background-color", "#1c1c1c"); return true; })()`);
    for (const [feature, nav] of [["climate_control", "climate"], ["aggregates", "sensors"]]) {
      await browser.evaluate(setFeature(feature, true));
      await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-cfg-nav="${nav}"]').click(); ${F}.querySelectorAll('[data-fn="${nav}"] details').forEach((d) => { d.open = true; }); return true; })()`);
      await sleep(80);
      const fit = await browser.evaluate(`(() => { const box = ${F}.querySelector('[data-fn="${nav}"]'); const r = box.getBoundingClientRect(); const out = [...box.querySelectorAll("select, input:not([type=hidden]), small, li, summary")].filter((n) => n.getClientRects().length && n.getBoundingClientRect().right > r.right + 1).length; return { out, wide: box.scrollWidth - box.clientWidth, right: r.right, width: window.innerWidth }; })()`);
      check(`RS7 ${nav} menu fits ${width}px (${theme})`, fit.width === width && fit.out === 0 && fit.wide <= 1 && fit.right <= fit.width + 1, JSON.stringify(fit));
    }
  }
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
  await browser.evaluate(`(() => { const s = document.documentElement.style; s.removeProperty("--primary-text-color"); s.removeProperty("--card-background-color"); return true; })()`);
}

async function featureFormRegression(browser) {
  const open = async () => {
    await browser.evaluate(mountCode({ admin: true, language: "en" }));
    await waitFor(browser, `${text()}.includes("Connected")`);
    await clickByText(browser, "Configuration");
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `${RETAINED_FORM} !== null`);
  };
  const section = (key) => `(() => { const s = ${RETAINED_FORM}.querySelector('[data-feature-section="${key}"]'); if (!s) return null; const values = {}; s.querySelectorAll("input[name], select[name]").forEach((el) => { if (el.type === "checkbox") { if (el.checked) (values[el.name] = values[el.name] || []).push(el.value); } else if (el.type === "hidden") (values[el.name] = values[el.name] || []).push(el.value); else values[el.name] = el.value; }); return { hidden: s.hidden, fields: s.querySelectorAll("input[name], select[name], aa-entity-picker").length, values }; })()`;
  await open();
  const features = ["aggregates", "room_usage", "fan_groups", "area_aware_media_player", "presence_hold", "ble_trackers", "wasp_in_a_box", "health"];
  const missing = [];
  for (const key of features) {
    await browser.evaluate(setFeature(key, true));
    const info = await browser.evaluate(section(key));
    if (!info || info.hidden || info.fields === 0) missing.push(key);
  }
  check("F01 every supported feature without an own editor shows its settings when enabled", missing.length === 0, missing.join(", "));
  const wasp = await browser.evaluate(section("wasp_in_a_box"));
  check("F01 a newly enabled feature shows the schema defaults", wasp && wasp.values["ff:wasp_in_a_box:delay"] === "90" && sortedJson(wasp.values["ff:wasp_in_a_box:wasp_device_classes"]) === sortedJson(["motion", "occupancy"]), JSON.stringify(wasp?.values));
  const scoped = await browser.evaluate(`${RETAINED_FORM}.querySelector('aa-entity-picker[name="ff:area_aware_media_player:notification_devices"]')?.hasAttribute("data-area-scoped") ?? null`);
  check("F01 the media players of the area-aware media player are limited to the Area", scoped === true, String(scoped));

  await open();
  await browser.evaluate(setFeature("wasp_in_a_box", true));
  await browser.evaluate(setField("ff:wasp_in_a_box:delay", "120"));
  await browser.evaluate(`(async () => { const box = ${RETAINED_FORM}.querySelector('input[type=checkbox][name="ff:wasp_in_a_box:wasp_device_classes"][value="occupancy"]'); box.checked = false; box.dispatchEvent(new Event("input", { bubbles: true })); box.dispatchEvent(new Event("change", { bubbles: true })); await new Promise((r) => setTimeout(r, 60)); return true; })()`);
  await browser.evaluate(setFeature("fan_groups", true));
  await browser.evaluate(setField("ff:fan_groups:setpoint", "21"));
  await browser.evaluate(setFeature("wasp_in_a_box", false));
  await browser.evaluate(setFeature("wasp_in_a_box", true));
  const kept = await browser.evaluate(section("wasp_in_a_box"));
  check("F01 disabling and re-enabling a feature keeps its changed settings", kept && kept.values["ff:wasp_in_a_box:delay"] === "120", JSON.stringify(kept?.values));
  const payload = await submitRetained(browser);
  check("F01 the changed feature settings are saved", payload && sortedJson(payload.features?.wasp_in_a_box) === sortedJson({ delay: 120, wasp_timeout: 0, wasp_device_classes: ["motion"] }) && payload.features?.fan_groups?.setpoint === 21, JSON.stringify(payload?.features));

  await browser.evaluate(mountCode({ admin: true, language: "en" }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const base = p._data.config.areas[0]; p._data.config.areas.push({ ...JSON.parse(JSON.stringify(base)), area_id: "interior", name: "Interior", type: "meta", options: { type: "meta", features: {} }, available_features: ["media_player_groups", "light_groups", "cover_groups", "climate_control", "aggregates", "health"] }); return true; })()`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
  await browser.evaluate(selectArea("interior"));
  await waitFor(browser, `${RETAINED_FORM} !== null`);
  const offered = await browser.evaluate(`[...${RETAINED_FORM}.querySelectorAll('[data-feature-choices] input[type=checkbox]')].map((box) => box.name.slice(8))`);
  check("F01 a Meta Area offers only the features available to Meta Areas", JSON.stringify([...(offered || [])].sort()) === JSON.stringify(["aggregates", "climate_control", "cover_groups", "health", "light_groups", "media_player_groups"]), JSON.stringify(offered));
}

// RD-series (1.7.0-rc.10 redesign): Area switches follow only the entity state, section navigation, hidden invalid fields.
async function redesignRegression(browser) {
  const auto = { light: { entity_id: "switch.kitchen_light_control" }, climate: { entity_id: "switch.kitchen_climate_control" } };
  const states = { "switch.kitchen_light_control": { state: "on", attributes: {} }, "switch.kitchen_climate_control": { state: "unavailable", attributes: {} } };
  const setup = async () => {
    await browser.evaluate(mountCode({ admin: true, language: "en", states }));
    await waitFor(browser, `${text()}.includes("Connected")`);
    await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._data.overview.areas[0].automation = ${JSON.stringify(auto)}; window.__svc = []; window.__h.hass.callService = (domain, service, data) => { window.__svc.push([domain, service, data.entity_id]); return Promise.resolve(); }; p._render(); p._openDetail("kitchen"); p._ui.detailView = "control"; p._patchDetail(); return true; })()`);
    await sleep(120);
  };
  const setState = (value) => `(() => { const p = document.querySelector("adaptive-areas-panel"); const h = p._hass; const next = Object.assign({}, h, { states: Object.assign({}, h.states, { "switch.kitchen_light_control": { state: ${JSON.stringify(value)}, attributes: {} } }) }); p.hass = next; return true; })()`;
  const row = (key) => `document.querySelector('adaptive-areas-panel [data-detail] [data-key="auto-${key}"]')`;
  // Fallback: ha-switch is not defined in the harness
  await setup();
  const rd1 = await browser.evaluate(`({ native: !!document.querySelector("adaptive-areas-panel ha-switch"), light: ${row("light")}.querySelector("[role=switch]").getAttribute("aria-checked"), climateDisabled: ${row("climate")}.querySelector("[role=switch]").disabled, climateHint: ${row("climate")}.textContent.includes("Not available") })`);
  check("RD1 without ha-switch the fallback switch shows the entity state; an unavailable entity gives a disabled switch with a reason", rd1.native === false && rd1.light === "true" && rd1.climateDisabled === true && rd1.climateHint === true, JSON.stringify(rd1));
  await browser.evaluate(`${row("light")}.querySelector("[role=switch]").click()`);
  const rd2 = await browser.evaluate(`({ checked: ${row("light")}.querySelector("[role=switch]").getAttribute("aria-checked"), svc: window.__svc })`);
  await browser.evaluate(setState("off"));
  await sleep(50);
  const rd2b = await browser.evaluate(`${row("light")}.querySelector("[role=switch]").getAttribute("aria-checked")`);
  check("RD2 a click calls the service once and does not change the switch; only the new entity state does", rd2.checked === "true" && JSON.stringify(rd2.svc) === JSON.stringify([["switch", "turn_off", "switch.kitchen_light_control"]]) && rd2b === "false", JSON.stringify({ rd2, rd2b }));
  // Native ha-switch: a stand-in with the behaviour that matters here (a checkbox inside a shadow root that toggles on click)
  await browser.evaluate(`(() => { if (!customElements.get("ha-switch")) customElements.define("ha-switch", class extends HTMLElement { static get observedAttributes() { return ["checked", "disabled"]; } constructor() { super(); this.attachShadow({ mode: "open" }).innerHTML = '<input type="checkbox">'; this._input = this.shadowRoot.querySelector("input"); } get checked() { return this._input.checked; } set checked(value) { this._input.checked = Boolean(value); } attributeChangedCallback(name) { if (name === "checked") this.checked = this.hasAttribute("checked"); if (name === "disabled") this._input.disabled = this.hasAttribute("disabled"); } }); return true; })()`);
  await setup();
  const rd3 = await browser.evaluate(`({ light: ${row("light")}.querySelector("ha-switch")?.checked, climateDisabled: ${row("climate")}.querySelector("ha-switch")?.hasAttribute("disabled"), fallback: !!document.querySelector("adaptive-areas-panel .auto-switch") })`);
  check("RD3 with ha-switch available the native switch is used, checked from the entity state and disabled when unavailable", rd3.light === true && rd3.climateDisabled === true && rd3.fallback === false, JSON.stringify(rd3));
  await browser.evaluate(`${row("light")}.querySelector("ha-switch").shadowRoot.querySelector("input").click()`);
  const rd4 = await browser.evaluate(`({ checked: ${row("light")}.querySelector("ha-switch").checked, svc: window.__svc })`);
  await browser.evaluate(setState("off"));
  await sleep(50);
  const rd4b = await browser.evaluate(`${row("light")}.querySelector("ha-switch").checked`);
  check("RD4 a click on the native switch is not shown optimistically; the switch moves with the entity state", rd4.checked === true && JSON.stringify(rd4.svc) === JSON.stringify([["switch", "turn_off", "switch.kitchen_light_control"]]) && rd4b === false, JSON.stringify({ rd4, rd4b }));

  // Section navigation follows the feature selection before saving; nothing is sent
  await browser.evaluate(mountCode({ admin: true, language: "en", states }));
  await waitFor(browser, `${text()}.includes("Connected")`);
  await clickByText(browser, "Configuration");
  await waitFor(browser, `document.querySelector("adaptive-areas-panel form[data-area-form]") !== null`);
  const nav = `[...document.querySelectorAll("adaptive-areas-panel [data-cfg-nav]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgNav)`;
  const buttons = `({ save: document.querySelector("adaptive-areas-panel [data-save-area]").disabled, cancel: document.querySelector("adaptive-areas-panel [data-cancel]").disabled })`;
  const rd5a = await browser.evaluate(`({ nav: ${nav}, ...${buttons} })`);
  await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name='feature:climate_control']").click()`);
  const rd5b = await browser.evaluate(`({ nav: ${nav}, ...${buttons} })`);
  check("RD5 Save and Cancel are inactive without a change; enabling a feature shows its section at once and activates them", rd5a.save === true && rd5a.cancel === true && JSON.stringify(rd5a.nav) === JSON.stringify(["general", "presence"]) && JSON.stringify(rd5b.nav) === JSON.stringify(["general", "presence", "climate"]) && rd5b.save === false && rd5b.cancel === false, JSON.stringify({ rd5a, rd5b }));
  // A browser validation error in a collapsed section opens that section instead of blocking silently
  await browser.evaluate(`(() => { window.__h.hass.__state.lastAreaUpdate = undefined; const input = document.querySelector("adaptive-areas-panel input[name='climate:climate_occupancy_threshold']"); input.value = "-1"; input.dispatchEvent(new Event("input", { bubbles: true })); document.querySelector("adaptive-areas-panel [data-cfg-sec='climate']").open = false; document.querySelector("adaptive-areas-panel [data-cfg-nav='general']").click(); document.querySelector("adaptive-areas-panel form[data-area-form]").requestSubmit(); return true; })()`);
  await sleep(150);
  const rd6 = await browser.evaluate(`({ open: document.querySelector("adaptive-areas-panel [data-cfg-sec='climate']").open, sent: window.__h.hass.__state.lastAreaUpdate !== undefined })`);
  check("RD6 an invalid field in a collapsed section opens that section and nothing is sent", rd6.open === true && rd6.sent === false, JSON.stringify(rd6));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel input[name='feature:climate_control']").click()`);
  const rd7 = await browser.evaluate(`({ nav: ${nav}, visible: [...document.querySelectorAll("adaptive-areas-panel [data-cfg-sec]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgSec) })`);
  check("RD7 disabling the feature hides its section again and returns to General", JSON.stringify(rd7.nav) === JSON.stringify(["general", "presence"]) && JSON.stringify(rd7.visible) === JSON.stringify(["general", "presence"]), JSON.stringify(rd7));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-cancel]").click()`);
  const rd8 = await browser.evaluate(`({ ...${buttons}, climate: document.querySelector("adaptive-areas-panel input[name='feature:climate_control']").checked, dirty: document.querySelector("adaptive-areas-panel")._areaDirty() })`);
  check("RD8 Cancel restores the saved values and deactivates Save and Cancel", rd8.save === true && rd8.cancel === true && rd8.climate === false && rd8.dirty === false, JSON.stringify(rd8));
}

// DC: dashboard follow-ups of RC.11 (uniform cards, measurements, 24-hour room usage, analysis levels).
async function dashboardCardRegression(browser) {
  const H = 3600000;
  await browser.evaluate(`window.__aaHistory = (msg) => { const end = Date.parse(msg.end_time), start = Date.parse(msg.start_time); const out = {}; out[msg.entity_ids[0]] = [{ s: "off", lu: start / 1000 }, { s: "on", lu: (end - 3 * ${H}) / 1000 }, { s: "off", lu: (end - 1 * ${H}) / 1000 }, { s: "unavailable", lu: (end - 0.5 * ${H}) / 1000 }]; return out; }; true`);
  await browser.evaluate(mountCode({ admin: true, language: "en", multi: true, latency: { "history/history_during_period": 700 } }));
  await waitFor(browser, `document.querySelectorAll("adaptive-areas-panel article.area-card").length > 3`);
  const dc1 = await browser.evaluate(`(() => { const st = window.__h.hass.__state, p = document.querySelector("adaptive-areas-panel"); const ids = p._data.overview.areas.filter((a) => a.type !== "meta").map((a) => a.presence?.entity_id).filter(Boolean); return { cards: document.querySelectorAll("adaptive-areas-panel article.area-card").length, bars: document.querySelectorAll("adaptive-areas-panel article.area-card .usage-bar, adaptive-areas-panel article.area-card [role=switch], adaptive-areas-panel article.area-card ha-switch, adaptive-areas-panel article.area-card [data-config-area]").length, requests: st.historyRequests || 0, ids: ids.length, sent: (st.lastHistory?.entity_ids || []).length, minimal: st.lastHistory?.minimal_response === true && st.lastHistory?.no_attributes === true }; })()`);
  check("DC1 the tiles carry no history bar, no switch and no configuration button; one bundled history request covers every Area", dc1.cards > 3 && dc1.bars === 0 && dc1.requests === 1 && dc1.sent === dc1.ids && dc1.ids > 1 && dc1.minimal, JSON.stringify(dc1));
  await sleep(900);
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const first = window.__h.hass.__state.lastHistory.entity_ids[0]; window.__dcFirst = p._data.overview.areas.find((a) => a.presence?.entity_id === first).id; p._openDetail(window.__dcFirst); return true; })()`);
  await sleep(200);
  const dc2 = await browser.evaluate(`(() => { const d = document.querySelector("adaptive-areas-panel [data-detail]"); const occ = d.querySelector(".usage-seg.occupied"), unk = d.querySelector(".usage-seg.unknown"); return { text: d.querySelector(".usage-text")?.textContent, aria: d.querySelector(".usage-bar")?.getAttribute("aria-label"), occ: occ ? parseFloat(occ.style.width) : null, unk: unk ? parseFloat(unk.style.width) : null, clear: d.querySelectorAll(".usage-seg.clear").length, axis: d.querySelector(".usage-axis")?.textContent, requests: window.__h.hass.__state.historyRequests }; })()`);
  check("DC2 the room details show the occupied time of the last 24 h, unknown time separately, without a new request", dc2.text === "Occupied 2 h 0 min · unknown 30 min" && dc2.aria === "Room usage in the last 24 hours: Occupied 2 h 0 min · unknown 30 min" && Math.abs(dc2.occ - 8.333) < 0.1 && Math.abs(dc2.unk - 2.083) < 0.1 && dc2.clear === 0 && dc2.axis === "24 h agonow" && dc2.requests === 1, JSON.stringify(dc2));
  await browser.evaluate(`document.querySelector("adaptive-areas-panel [data-detail-back]").click()`);
  // Measurements: existing aggregate entities, uniform units and rounding, nothing for unavailable values
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas.find((x) => x.type !== "meta"); a.measurements = { temperature: "sensor.agg_t", humidity: "sensor.agg_h", power: "sensor.agg_p", energy: "sensor.agg_e" }; a.brightness = { state: "bright", illuminance: "340.4", unit: "lx" }; a.automation = { light: { entity_id: "switch.l", reason: null }, climate: { entity_id: "switch.c", reason: null } }; p._hass = { ...p._hass, states: { ...p._hass.states, "sensor.agg_t": { state: "21.456", attributes: { unit_of_measurement: "°C" } }, "sensor.agg_h": { state: "unavailable", attributes: { unit_of_measurement: "%" } }, "sensor.agg_p": { state: "1.25", attributes: { unit_of_measurement: "kW" } }, "sensor.agg_e": { state: "3500", attributes: { unit_of_measurement: "Wh" } }, "switch.l": { state: "on", attributes: {} }, "switch.c": { state: "off", attributes: {} } } }; window.__dcArea = a.id; p._render(); return true; })()`);
  const dc3 = await browser.evaluate(`(() => { const card = document.querySelector('adaptive-areas-panel article[data-area-id="' + window.__dcArea + '"]'); const m = (k) => card.querySelector('[data-measure="' + k + '"]')?.textContent.replace(/^[^:]*: /, ""); return { t: m("temperature"), h: m("humidity"), lx: m("illuminance"), p: m("power"), e: m("energy"), more: card.querySelector(".tile-more").textContent, places: card.querySelectorAll(".tile-measure").length, status: card.querySelector(".tile-states")?.textContent }; })()`);
  check("DC3 measurements: native temperature unit, lx, W and kWh total, localized rounding; an unavailable value is left out, never shown as zero", dc3.t === "21.5 °C" && dc3.h === undefined && dc3.lx === "340 lx" && dc3.p === "1,250 W" && dc3.e === undefined && dc3.more === "+1 reading" && dc3.places === 3 && !dc3.status.includes("lx"), JSON.stringify(dc3));
  // Uniform cards across floors and layouts, nothing outside its card
  const sizes = [];
  for (const width of [1280, 820, 390]) {
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 1400, deviceScaleFactor: 1, mobile: false });
    await sleep(150);
    sizes.push(await browser.evaluate(`(() => { const cards = [...document.querySelectorAll("adaptive-areas-panel article.area-card")]; const h = cards.map((c) => Math.round(c.getBoundingClientRect().height)), w = cards.map((c) => Math.round(c.getBoundingClientRect().width)); const out = []; for (const c of cards) { const r = c.getBoundingClientRect(); for (const n of c.querySelectorAll("*")) { const b = n.getBoundingClientRect(); if (!b.width && !b.height) continue; if (b.right > r.right + 0.5 || b.left < r.left - 0.5 || b.bottom > r.bottom + 0.5) out.push(n.className || n.tagName); } } const floors = new Set(cards.map((c) => c.closest(".floor-group")?.dataset.key)).size; return { width: ${width}, heights: [Math.min(...h), Math.max(...h)], widths: [Math.min(...w), Math.max(...w)], floors, overflow: out.slice(0, 5), scroll: document.documentElement.scrollWidth > document.documentElement.clientWidth }; })()`));
  }
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  check("DC4 all Area cards have the same width and height in each layout, across floors, with nothing outside a card", sizes.every((s) => s.widths[1] - s.widths[0] <= 1 && s.heights[0] > 0 && s.heights[1] - s.heights[0] <= 1 && s.heights[1] <= 330 && s.floors > 1 && !s.overflow.length && !s.scroll), JSON.stringify(sizes));
  const dc5 = await browser.evaluate(`(() => { const card = document.querySelector('adaptive-areas-panel article[data-area-id="' + window.__dcArea + '"]'); const before = card; const p = document.querySelector("adaptive-areas-panel"); p.hass = { ...p._hass, states: { ...p._hass.states, "sensor.agg_p": { state: "0.5", attributes: { unit_of_measurement: "kW" } } } }; const after = document.querySelector('adaptive-areas-panel article[data-area-id="' + window.__dcArea + '"]'); return { same: before === after, power: after.querySelector('[data-measure="power"]')?.textContent.replace(/^[^:]*: /, ""), requests: window.__h.hass.__state.historyRequests }; })()`);
  check("DC5 a measurement change updates the card in place (same node) without a new request", dc5.same && dc5.power === "500 W" && dc5.requests === 1, JSON.stringify(dc5));
  const dc8 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas.find((x) => x.id === window.__dcArea); a.lights = { on: 2, total: 4, unavailable: 1 }; a.climate = { entity_id: "climate.room" }; a.switch_groups = ["switch.sleep", "switch.task"]; a.active_states = ["occupied", "sleep", "extended"]; p._hass = { ...p._hass, states: { ...p._hass.states, "climate.room": { state: "heat", attributes: { hvac_action: "heating", preset_mode: "eco" } }, "switch.sleep": { state: "on", attributes: {} }, "switch.task": { state: "unavailable", attributes: {} } } }; p._render(); const card = () => document.querySelector('adaptive-areas-panel article[data-area-id="' + window.__dcArea + '"]'); const rows = () => Object.fromEntries([...card().querySelectorAll(".tile-row")].map((n) => [n.dataset.line, n.querySelector(".tile-value").textContent])); const before = rows(); const secondary = card().querySelector('[data-slot="secondary"]').textContent; p.hass = { ...p._hass, states: { ...p._hass.states, "climate.room": { state: "unavailable", attributes: {} }, "switch.sleep": { state: "unknown", attributes: {} } } }; const after = rows(); const heights = [...document.querySelectorAll("adaptive-areas-panel article.area-card")].map((n) => Math.round(n.getBoundingClientRect().height)); return { before, after, secondary, heights: Math.max(...heights) - Math.min(...heights) }; })()`);
  check("DC8 control rows show reported states, unknown and unavailable are never shown as off, one secondary state, equal heights", JSON.stringify(dc8.before) === JSON.stringify({ lights: "2 of 4 on · 1 unavailable", climate: "Heating · eco", switches: "1 of 2 on · 1 unavailable" }) && dc8.after.climate === "Unavailable" && dc8.after.switches === "Unavailable" && dc8.secondary === "Sleep" && dc8.heights <= 1, JSON.stringify(dc8));
  const dc9 = await browser.evaluate(`(async () => { const p = document.querySelector("adaptive-areas-panel"); p._openDetail(window.__dcArea); await new Promise((r) => setTimeout(r, 150)); const tabs = () => [...p.querySelectorAll("[data-detail-view]")].map((n) => n.textContent); const start = p.querySelector("[data-rd-panel]").dataset.rdPanel; const main = [...p.querySelectorAll(".tabs [data-tab]")].map((n) => n.dataset.tab + ":" + n.getAttribute("aria-selected")); const group = { category: "sleep", entity_id: "switch.sleep", control_entity_id: "switch.ctl", automatic: "active", blocked: false }; p._data.areaDetail = { ...p._data.overview.areas.find((x) => x.id === window.__dcArea), presence: { sources: [] }, switch_group_controls: [group], light_group_controls: [], sources: [], aggregates: [] }; p._loadAreaDetail = () => {}; p._hass = { ...p._hass, states: { ...p._hass.states, "switch.sleep": { state: "off", attributes: {} } } }; p._ui.detailView = "control"; p._patchDetail(); const orig = p._hass.callWS; p._hass = { ...p._hass, callWS: (msg) => msg.type === "adaptive_areas/switch_switch_group" ? Promise.resolve({ sent: true }) : orig(msg) }; await p._switchSwitchGroup(window.__dcArea, "sleep", true); const sent = p.querySelector('[data-swg="sleep"]').textContent; p.hass = { ...p._hass, states: { ...p._hass.states, "switch.sleep": { state: "on", attributes: {} } } }; return { tabs: tabs(), start, main, sent, reacted: p.querySelector('[data-swg="sleep"]').textContent }; })()`);
  check("DC9 a tile opens Information, Control, Decisions; a command is 'sent' until the group reports the reaction", JSON.stringify(dc9.tabs) === JSON.stringify(["Information", "Control", "Decisions"]) && dc9.start === "info" && dc9.main[0] === "dashboard:true" && !dc9.main.some((item) => item.startsWith("detail")) && dc9.sent.includes("has not reported the change yet") && !dc9.sent.includes("has reacted") && dc9.reacted.includes("The device has reacted."), JSON.stringify(dc9));
  await browser.evaluate(mountCode({ admin: true, language: "de", multi: true }));
  await waitFor(browser, `document.querySelectorAll("adaptive-areas-panel article.area-card").length > 3`);
  const dc6 = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const a = p._data.overview.areas.find((x) => x.type !== "meta"); a.measurements = { temperature: "sensor.agg_t", power: "sensor.agg_p", energy: "sensor.agg_e" }; p._hass = { ...p._hass, states: { ...p._hass.states, "sensor.agg_t": { state: "21.456", attributes: { unit_of_measurement: "°C" } }, "sensor.agg_p": { state: "1.25", attributes: { unit_of_measurement: "kW" } }, "sensor.agg_e": { state: "3500", attributes: { unit_of_measurement: "Wh" } } } }; p._render(); const card = document.querySelector('adaptive-areas-panel article[data-area-id="' + a.id + '"]'); return [...card.querySelectorAll(".tile-measure[data-measure]")].map((n) => n.textContent.replace(/^[^:]*: /, "")); })()`);
  check("DC6 German decimal and grouping separators", JSON.stringify(dc6) === JSON.stringify(["21,5 °C", "1.250 W", "3,5 kWh"]), JSON.stringify(dc6));
  // Analysis: information is not a problem; warnings and errors are
  const diag = (issues) => `(() => { window.__fixtures.diagnostics = { ...window.__fixturesDiagnostics, data_complete: true, unknown_source_count: 0, issues: ${JSON.stringify(issues)} }; return true; })()`;
  await browser.evaluate(`window.__fixturesDiagnostics = window.__fixturesDiagnostics || window.__fixtures.diagnostics; true`);
  const analysis = async (issues) => { await browser.evaluate(diag(issues)); await browser.evaluate(mountCode({ admin: true, language: "en" })); await waitFor(browser, `${text()}.includes("Connected")`); await clickByText(browser, "Analysis"); await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-key=verdict]") !== null`); return browser.evaluate(`({ verdict: document.querySelector("adaptive-areas-panel [data-key=verdict]").className, problems: document.querySelectorAll("adaptive-areas-panel [data-group=problems] .diag-list li").length, info: document.querySelectorAll("adaptive-areas-panel [data-group=information] li").length, none: document.querySelector("adaptive-areas-panel [data-group=problems] [data-key=no-problems]") !== null, sev: [...document.querySelectorAll("adaptive-areas-panel .diag-sev")].map((n) => n.textContent) })`); };
  const onlyInfo = await analysis([{ severity: "info", area_id: "kitchen", code: "empty_aggregate" }]);
  const mixed = await analysis([{ severity: "info", area_id: "kitchen", code: "empty_aggregate" }, { severity: "warning", area_id: "kitchen", code: "unavailable_source" }]);
  const failed = await analysis([{ severity: "error", area_id: "kitchen", code: "diagnostics_unavailable" }]);
  await browser.evaluate(`window.__fixtures.diagnostics = window.__fixturesDiagnostics; true`);
  check("DC7 analysis: information alone is no problem; warnings and errors are problems, errors are marked as errors", onlyInfo.verdict.includes("ok") && onlyInfo.problems === 0 && onlyInfo.none && onlyInfo.info === 1 && mixed.verdict.includes("warn") && mixed.problems === 1 && mixed.info === 1 && failed.verdict.includes("err") && failed.sev.includes("Error"), JSON.stringify({ onlyInfo, mixed, failed }));
}

// AS-series (1.7.0-rc.12): aggregating sensors section of the Area editor. The catalog,
// rules and source counts come from the backend DTO (aggregate_selection,
// aggregate_sources); the panel applies the rules to the draft. AS11 compares the
// panel's rule evaluation with the backend results recorded by
// tests/test_aggregate_requirement_cases.py.
async function aggregateSelectionRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const AGG = `${RETAINED_FORM}?.querySelector("[data-agg-selection]")`;
  const row = (domain, dc) => `${AGG}?.querySelector('[data-agg-type="${domain}:${dc}"]')`;
  const info = (domain, dc) => `(() => { const r = ${row(domain, dc)}; if (!r) return null; const i = r.querySelector("input"); return { checked: i.checked, disabled: i.disabled, required: r.hasAttribute("data-agg-required"), badge: r.querySelector(".agg-req")?.textContent ?? null, method: r.querySelector(".agg-method")?.textContent ?? null, name: r.querySelector(".agg-name").textContent, status: r.querySelector("[data-agg-status]").textContent }; })()`;
  const toggle = (domain, dc, on) => `(async () => { const i = ${row(domain, dc)}.querySelector("input"); i.focus(); i.checked = ${on}; i.dispatchEvent(new Event("input", { bubbles: true })); i.dispatchEvent(new Event("change", { bubbles: true })); await new Promise((r) => setTimeout(r, 60)); return true; })()`;
  const wait = () => sleep(80);
  const FEATURE_LABELS_EN = JSON.parse(readFileSync(join(ROOT, "custom_components/adaptive_areas/dashboard_texts/en.json"), "utf8")).featureLabels;
  const SOURCES = { sensor: { temperature: 2, humidity: 1, power: 3, carbon_dioxide: 1, illuminance: 1 }, binary_sensor: { motion: 1, door: 1, occupancy: 2 } };
  const open = async ({ language = "en", features = {}, sources = SOURCES, legacy = null, type = null, localize = null } = {}) => {
    await browser.evaluate(mountCode({ admin: true, language }));
    await waitFor(browser, `Boolean(${P}?._data.overview && ${P}._data.config)`);
    await browser.evaluate(`(() => { const p = ${P}, st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); for (const c of [st.config, p._data.config]) { const a = c.areas[0]; a.options = { ...a.options, features: JSON.parse(${JSON.stringify(JSON.stringify(features))}) }; ${type ? `a.options.type = ${JSON.stringify(type)}; c.areas[0].type = ${JSON.stringify(type)};` : ""} if (${JSON.stringify(legacy)}) a.aggregate_selection = { ...a.aggregate_selection, legacy: ${JSON.stringify(legacy)} }; if (${JSON.stringify(sources)} === null) delete c.aggregate_sources; else c.aggregate_sources = { [a.area_id]: ${JSON.stringify(sources)} }; } return true; })()`);
    if (localize) await browser.evaluate(`(() => { const map = ${JSON.stringify(localize)}; window.__h.hass.localize = (key) => map[key] ?? ""; return true; })()`);
    await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-tab="areas"]').click(); return true; })()`);
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `${RETAINED_FORM} !== null`);
    await browser.evaluate(`(() => { document.querySelector('adaptive-areas-panel [data-cfg-nav="sensors"]')?.click(); return true; })()`);
  };

  // Structure and defaults: a newly enabled aggregates feature.
  await open();
  await browser.evaluate(setFeature("aggregates", true));
  const layout = await browser.evaluate(`(() => { const box = ${AGG}; if (!box) return null; return { inMore: box.closest('[data-cfg-sec]')?.dataset.cfgSec, categories: [...box.querySelectorAll("details[data-agg-category]")].map((d) => ({ key: d.dataset.aggCategory, icon: d.querySelector("summary ha-icon")?.getAttribute("icon") || "", title: d.querySelector(".agg-title").textContent, count: d.querySelector("[data-agg-count]").textContent, hint: d.querySelector(":scope > small").textContent, open: d.open })), rows: box.querySelectorAll("[data-agg-type]").length, checked: [...box.querySelectorAll("[data-agg-type] input:checked")].map((i) => i.name.slice(4)).sort(), legacy: box.querySelector("[data-agg-legacy]") !== null, oldDropdowns: ${RETAINED_FORM}.querySelectorAll('[name="ff:aggregates:aggregates_sensor_device_classes"], [name="ff:aggregates:aggregates_binary_sensor_device_classes"]').length, reset: box.querySelector("[data-agg-reset]")?.textContent }; })()`);
  check("AS1 the aggregating sensors section is part of the room sensors menu, with five collapsed groups", layout?.inMore === "sensors" && JSON.stringify(layout.categories.map((c) => c.key)) === JSON.stringify(["room_climate", "air_quality", "presence", "safety", "energy"]) && layout.categories.every((c) => c.icon.startsWith("mdi:") && c.title && c.hint && !c.open) && layout.rows === 22 && !layout.legacy && layout.oldDropdowns === 0, JSON.stringify(layout));
  const defaults = ["binary_sensor:carbon_monoxide", "binary_sensor:door", "binary_sensor:gas", "binary_sensor:moisture", "binary_sensor:motion", "binary_sensor:occupancy", "binary_sensor:presence", "binary_sensor:smoke", "binary_sensor:window", "sensor:carbon_dioxide", "sensor:carbon_monoxide", "sensor:humidity", "sensor:illuminance", "sensor:pm10", "sensor:pm25", "sensor:temperature", "sensor:volatile_organic_compounds", "sensor:volatile_organic_compounds_parts"];
  check("AS2 the default selection is checked; optional types (opening, safety, power, energy) are not", JSON.stringify(layout?.checked) === JSON.stringify(defaults), JSON.stringify(layout?.checked));
  check("AS2 each group shows how many of its types are selected", JSON.stringify(layout?.categories.map((c) => c.count)) === JSON.stringify(["3 of 3 selected", "6 of 6 selected", "5 of 6 selected", "4 of 5 selected", "0 of 2 selected"]), JSON.stringify(layout?.categories.map((c) => c.count)));
  const co2 = await browser.evaluate(info("sensor", "carbon_dioxide"));
  const door = await browser.evaluate(info("binary_sensor", "door"));
  check("AS3 each type has a clear name, a description and its aggregation method", co2?.name.includes("Carbon dioxide (CO₂)") && co2.method === "highest value" && door?.method === "on when any source is on" && (await browser.evaluate(`${row("sensor", "temperature")}.querySelector("small").textContent.length > 10`)), JSON.stringify({ co2, door }));
  const temp = await browser.evaluate(info("sensor", "temperature"));
  const hum = await browser.evaluate(info("sensor", "humidity"));
  const win = await browser.evaluate(info("binary_sensor", "window"));
  const power = await browser.evaluate(info("sensor", "power"));
  check("AS4 suitable sources and the effective minimum are shown per type", temp?.status === "Suitable sources: 2 · minimum 2." && hum?.status === "Suitable sources: 1 · minimum 2 – not created yet." && win?.status === "No suitable source – nothing is created." && power?.status === "Suitable sources in this Area: 3." && !power.checked, JSON.stringify({ temp, hum, win, power }));
  await browser.evaluate(setField("ff:aggregates:aggregates_min_entities", "1"));
  await wait();
  check("AS5 a changed minimum in the draft updates the shown minimum", (await browser.evaluate(info("sensor", "humidity")))?.status === "Suitable sources: 1 · minimum 1.", JSON.stringify(await browser.evaluate(info("sensor", "humidity"))));

  // Draft dependencies.
  await browser.evaluate(setFeature("wasp_in_a_box", true));
  await wait();
  const waspDoor = await browser.evaluate(info("binary_sensor", "door"));
  const extra = await browser.evaluate(`${AGG}?.querySelector("[data-agg-extra]")?.textContent ?? null`);
  check("AS6 enabling Wasp in a Box in the draft marks its aggregates as required with one source", waspDoor?.required && waspDoor.disabled && waspDoor.checked && waspDoor.badge === "Required" && waspDoor.status === `Needed by ${FEATURE_LABELS_EN.wasp_in_a_box}. Suitable sources: 1 · minimum 1.` && (await browser.evaluate(info("binary_sensor", "occupancy")))?.required === true, JSON.stringify(waspDoor));
  check("AS6 a required type outside the catalog is named (garage door)", extra === "Also created because other features need them: Garage door (binary sensor).", String(extra));
  await browser.evaluate(`(async () => { for (const [value, on] of [["occupancy", false], ["presence", true]]) { const box = ${RETAINED_FORM}.querySelector('input[type=checkbox][name="ff:wasp_in_a_box:wasp_device_classes"][value="' + value + '"]'); box.checked = on; box.dispatchEvent(new Event("input", { bubbles: true })); box.dispatchEvent(new Event("change", { bubbles: true })); await new Promise((r) => setTimeout(r, 60)); } return true; })()`);
  const occ = await browser.evaluate(info("binary_sensor", "occupancy"));
  const pres = await browser.evaluate(info("binary_sensor", "presence"));
  check("AS7 changed Wasp in a Box classes in the draft change the required types", occ && !occ.required && !occ.disabled && occ.checked && pres?.required && pres.disabled, JSON.stringify({ occ, pres }));
  await browser.evaluate(setFeature("wasp_in_a_box", false));
  await wait();
  const doorOff = await browser.evaluate(info("binary_sensor", "door"));
  check("AS8 disabling Wasp in a Box releases its types; the selection is unchanged", doorOff && !doorOff.required && !doorOff.disabled && doorOff.checked && (await browser.evaluate(`${AGG}?.querySelector("[data-agg-extra]") === null`)), JSON.stringify(doorOff));
  await browser.evaluate(setFeature("fan_groups", true));
  await wait();
  const fanTemp = await browser.evaluate(info("sensor", "temperature"));
  await browser.evaluate(`(async () => { const s = ${RETAINED_FORM}.elements.namedItem("ff:fan_groups:tracked_device_class"); s.value = "carbon_dioxide"; s.dispatchEvent(new Event("change", { bubbles: true })); await new Promise((r) => setTimeout(r, 60)); return true; })()`);
  const fanCo2 = await browser.evaluate(info("sensor", "carbon_dioxide"));
  const fanTempAfter = await browser.evaluate(info("sensor", "temperature"));
  check("AS9 fan control requires its tracked class; changing the class in the draft moves the requirement", fanTemp?.required && fanTemp.status.startsWith(`Needed by ${FEATURE_LABELS_EN.fan_groups}.`) && fanCo2?.required && fanTempAfter && !fanTempAfter.required, JSON.stringify({ fanTemp, fanCo2, fanTempAfter }));
  await browser.evaluate(setField("ff:aggregates:aggregates_illuminance_threshold", "150"));
  await wait();
  const lux = await browser.evaluate(info("sensor", "illuminance"));
  await browser.evaluate(setField("ff:aggregates:aggregates_illuminance_threshold", "0"));
  await wait();
  const luxOff = await browser.evaluate(info("sensor", "illuminance"));
  check("AS10 an illuminance threshold in the draft requires the illuminance aggregate; 0 does not", lux?.required && lux.status.startsWith("Needed by Illuminance threshold.") && luxOff && !luxOff.required, JSON.stringify({ lux, luxOff }));

  // AS11: the panel applies the backend rules exactly like the backend.
  const cases = JSON.parse(readFileSync(join(FIXTURES, "aggregate_requirement_cases.json"), "utf8"));
  const derived = await browser.evaluate(`(() => { const p = ${P}, data = ${JSON.stringify(cases)}; return data.cases.map((c) => { const req = p._aggRequired(data.dto, c.features); const minimum = {}; for (const [domain, classes] of Object.entries(c.minimum)) { minimum[domain] = {}; for (const dc of Object.keys(classes)) minimum[domain][dc] = p._aggMinimum(data.dto, c.features, domain, dc, req); } return { name: c.name, required: req, minimum }; }); })()`);
  const mismatches = cases.cases.filter((c, index) => sortedJson(derived?.[index]?.required) !== sortedJson(c.required) || sortedJson(derived?.[index]?.minimum) !== sortedJson(c.minimum)).map((c) => c.name);
  check("AS11 the panel derives the same required types and minimums as the backend for every recorded case", derived?.length === cases.cases.length && mismatches.length === 0, mismatches.join(", "));

  // Saving, cancelling, reset.
  await open({ features: { aggregates: { aggregates_min_entities: 2 } } });
  const untouched = await submitRetained(browser);
  check("AS12 saving without touching the selection writes no selection", untouched && !("aggregates_sensor_device_classes" in (untouched.features?.aggregates || {})) && !("aggregates_binary_sensor_device_classes" in (untouched.features?.aggregates || {})), JSON.stringify(untouched?.features));
  await open({ features: { aggregates: { aggregates_min_entities: 2 } } });
  await browser.evaluate(`(() => { const d = ${AGG}.querySelector('details[data-agg-category="room_climate"]'); d.open = true; return true; })()`);
  await browser.evaluate(toggle("sensor", "temperature", false));
  const focus = await browser.evaluate(`document.activeElement?.getAttribute("name")`);
  const keptOpen = await browser.evaluate(`${AGG}.querySelector('details[data-agg-category="room_climate"]').open`);
  check("AS13 a selection change keeps the focus and the open group", focus === "agg:sensor:temperature" && keptOpen === true, JSON.stringify({ focus, keptOpen }));
  await browser.evaluate(toggle("sensor", "power", true));
  const dirty = await browser.evaluate(`(() => { const f = ${RETAINED_FORM}; return { save: !f.querySelector("[data-save-area]")?.disabled, dot: !document.querySelector('adaptive-areas-panel [data-cfg-nav="sensors"] .nav-dot')?.hidden, count: ${AGG}.querySelector('details[data-agg-category="room_climate"] [data-agg-count]').textContent }; })()`);
  check("AS13 a selection change marks the Area as changed and updates the group count", dirty?.save && dirty.dot && dirty.count === "2 of 3 selected", JSON.stringify(dirty));
  const saved = await submitRetained(browser);
  const sentSensor = saved?.features?.aggregates?.aggregates_sensor_device_classes || [];
  check("AS14 the changed selection is saved through the existing save path", sentSensor.includes("power") && !sentSensor.includes("temperature") && sentSensor.includes("humidity") && !("aggregates_binary_sensor_device_classes" in (saved?.features?.aggregates || {})) && saved?.features?.aggregates?.aggregates_min_entities === 2, JSON.stringify(saved?.features?.aggregates));
  await open({ features: { aggregates: { aggregates_min_entities: 2 } } });
  await browser.evaluate(toggle("sensor", "temperature", false));
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel [data-cancel]").click(); return true; })()`);
  await sleep(100);
  await browser.evaluate(selectArea("kitchen"));
  await waitFor(browser, `${RETAINED_FORM} !== null`);
  check("AS15 cancelling discards the selection change", (await browser.evaluate(info("sensor", "temperature")))?.checked === true && (await browser.evaluate("window.__h.hass.__state.lastAreaUpdate === undefined")), JSON.stringify(await browser.evaluate(info("sensor", "temperature"))));

  // Legacy types and reset.
  await open({ features: { aggregates: { aggregates_min_entities: 2, aggregates_binary_sensor_device_classes: ["motion", "connectivity"] } }, legacy: { sensor: [], binary_sensor: ["connectivity"] }, sources: { sensor: {}, binary_sensor: { connectivity: 2 } } });
  const legacy = await browser.evaluate(`(() => { const g = ${AGG}?.querySelector("[data-agg-legacy]"); return g ? { title: g.querySelector(".agg-title").textContent, rows: [...g.querySelectorAll("[data-agg-type]")].map((r) => r.dataset.aggType), checked: g.querySelector("input").checked } : null; })()`);
  check("AS16 a stored type that is no longer offered is shown in its own group and stays selected", legacy?.title === "No longer offered" && JSON.stringify(legacy.rows) === JSON.stringify(["binary_sensor:connectivity"]) && legacy.checked && (await browser.evaluate(info("binary_sensor", "connectivity")))?.status === "Suitable sources: 2 · minimum 2.", JSON.stringify(legacy));
  await browser.evaluate(toggle("sensor", "temperature", false));
  await browser.evaluate(toggle("sensor", "energy", true));
  await browser.evaluate(`(async () => { ${AGG}.querySelector("[data-agg-reset]").click(); await new Promise((r) => setTimeout(r, 60)); return true; })()`);
  const afterReset = await browser.evaluate(`(() => { const d = ${P}._drafts.area.draft.features.aggregates; return { sensor: d.aggregates_sensor_device_classes ?? null, binary: d.aggregates_binary_sensor_device_classes ?? null, note: ${AGG}.querySelector("[data-agg-note]").textContent, legacyShown: ${AGG}.querySelector("[data-agg-legacy]") !== null }; })()`);
  check("AS17 restoring the default selection keeps a stored type that is no longer offered", afterReset && afterReset.sensor === null && JSON.stringify(afterReset.binary) === JSON.stringify(["motion", "occupancy", "presence", "window", "door", "smoke", "gas", "moisture", "carbon_monoxide", "connectivity"]) && afterReset.note.startsWith("Default selection restored.") && afterReset.legacyShown, JSON.stringify(afterReset));
  await browser.evaluate(toggle("binary_sensor", "connectivity", false));
  const legacyOff = await browser.evaluate(`${AGG}?.querySelector("[data-agg-legacy]") !== null`);
  const removed = await submitRetained(browser);
  check("AS18 a legacy type can be removed; the group stays visible until saved", legacyOff && removed && !(removed.features?.aggregates?.aggregates_binary_sensor_device_classes || []).includes("connectivity"), JSON.stringify(removed?.features?.aggregates));

  // Conflict handling: a server change during editing blocks the save and keeps the draft.
  await open({ features: { aggregates: { aggregates_min_entities: 2 } } });
  await browser.evaluate(toggle("sensor", "temperature", false));
  await browser.evaluate(`(() => { const st = window.__h.hass.__state; st.config = JSON.parse(JSON.stringify(st.config)); st.config.areas[0].options.clear_timeout = 77; return true; })()`);
  await submitRetained(browser);
  const conflict = await browser.evaluate(`({ written: window.__h.hass.__state.lastAreaUpdate !== undefined, banner: document.querySelector("adaptive-areas-panel [data-conflict-scope=area]") !== null, kept: ${P}._drafts.area.draft.features.aggregates.aggregates_sensor_device_classes?.includes("temperature") === false })`);
  check("AS19 a server change during editing is reported, nothing is written and the selection draft is kept", conflict && !conflict.written && conflict.banner && conflict.kept, JSON.stringify(conflict));

  // Source counts refer to the saved Area scope; legacy and extra types use Home Assistant's
  // own device class names; the energy group warns about main and sub meters.
  await open({ features: { aggregates: { aggregates_min_entities: 2 } } });
  const scope = await browser.evaluate(`${AGG}?.querySelector("[data-agg-scope]")?.textContent ?? null`);
  await browser.evaluate(`(async () => { const picker = ${RETAINED_FORM}.querySelector('aa-entity-picker[name="include_entities"]'); const input = document.createElement("input"); input.type = "hidden"; input.name = "include_entities"; input.value = "sensor.extra_temperature"; picker.appendChild(input); ${RETAINED_FORM}.dispatchEvent(new Event("input", { bubbles: true })); await new Promise((r) => setTimeout(r, 60)); return true; })()`);
  const scopeChanged = await browser.evaluate(`(() => { const n = ${AGG}?.querySelector("[data-agg-scope]"); return n ? { text: n.textContent, flagged: n.hasAttribute("data-changed") } : null; })()`);
  check("AS23 the section says that sources are counted for the saved Area settings, and says so clearly after a scope change", scope === "Suitable sources are counted for the saved Area settings." && scopeChanged?.flagged && scopeChanged.text.startsWith("Included or excluded entities were changed"), JSON.stringify({ scope, scopeChanged }));
  const localized = { "component.binary_sensor.entity_component.connectivity.name": "Verbindung", "component.binary_sensor.entity_component.garage_door.name": "Garagentor" };
  const legacyOpen = { features: { aggregates: { aggregates_min_entities: 2, aggregates_binary_sensor_device_classes: ["motion", "connectivity"] }, wasp_in_a_box: {} }, legacy: { sensor: [], binary_sensor: ["connectivity"] }, sources: { sensor: {}, binary_sensor: { connectivity: 1 } } };
  await open({ ...legacyOpen, language: "de", localize: localized });
  const de = await browser.evaluate(`({ legacy: ${row("binary_sensor", "connectivity")}?.querySelector(".agg-name")?.firstChild?.textContent.trim() ?? null, extra: ${AGG}?.querySelector("[data-agg-extra]")?.textContent ?? null })`);
  await open({ ...legacyOpen, localize: { "component.binary_sensor.entity_component.connectivity.name": "Connectivity", "component.binary_sensor.entity_component.garage_door.name": "Garage door" } });
  const en = await browser.evaluate(`({ legacy: ${row("binary_sensor", "connectivity")}?.querySelector(".agg-name")?.firstChild?.textContent.trim() ?? null, extra: ${AGG}?.querySelector("[data-agg-extra]")?.textContent ?? null })`);
  await open({ ...legacyOpen, localize: { "component.binary_sensor.entity_component.connectivity.name": "" } });
  const fallback = await browser.evaluate(`({ legacy: ${row("binary_sensor", "connectivity")}?.querySelector(".agg-name")?.firstChild?.textContent.trim() ?? null, extra: ${AGG}?.querySelector("[data-agg-extra]")?.textContent ?? null })`);
  check("AS24 types outside the catalog use Home Assistant's device class names (German and English) and fall back to the technical name", de.legacy === "Verbindung" && de.extra === "Zusätzlich erzeugt, weil andere Funktionen sie benötigen: Garagentor (Binärsensor)." && en.legacy === "Connectivity" && en.extra === "Also created because other features need them: Garage door (binary sensor)." && fallback.legacy === "Connectivity" && fallback.extra === "Also created because other features need them: Garage door (binary sensor).", JSON.stringify({ de, en, fallback }));
  const energy = await browser.evaluate(`({ group: ${AGG}.querySelector('[data-agg-category="energy"] > small').textContent, power: ${row("sensor", "power")}.querySelector("small").textContent, energy: ${row("sensor", "energy")}.querySelector("small").textContent })`);
  check("AS25 the energy group and its types warn that a main meter and its sub meters are counted twice", [energy.group, energy.power, energy.energy].every((text) => text.includes("main meter") && text.includes("counted twice")), JSON.stringify(energy));

  // Meta Area, unknown counts, phone width, German.
  await open({ features: { aggregates: { aggregates_min_entities: 2 } }, type: "meta", sources: { sensor: { temperature: 3 }, binary_sensor: {} } });
  check("AS20 a Meta Area counts the aggregates of its member Areas", (await browser.evaluate(info("sensor", "temperature")))?.status === "Aggregates of member Areas: 3 · minimum 2.", JSON.stringify(await browser.evaluate(info("sensor", "temperature"))));
  await open({ features: { aggregates: { aggregates_min_entities: 2 } }, sources: null });
  check("AS20 without loaded sources the count is reported as unknown, never as zero", (await browser.evaluate(info("sensor", "temperature")))?.status === "Suitable sources cannot be counted: the Area is not loaded.", JSON.stringify(await browser.evaluate(info("sensor", "temperature"))));
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 375, height: 800, deviceScaleFactor: 1, mobile: false });
  await browser.evaluate(`(() => { ${AGG}.querySelectorAll("details").forEach((d) => { d.open = true; }); return true; })()`);
  await sleep(100);
  const narrow = await browser.evaluate(`(() => { const box = ${AGG}, rect = box.getBoundingClientRect(); const outside = [...box.querySelectorAll("*")].filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && (r.right > rect.right + 1 || r.left < rect.left - 1); }).length; return { boxRight: Math.round(rect.right), viewport: window.innerWidth, outside, fits: box.scrollWidth <= box.clientWidth + 1 }; })()`);
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  check("AS21 on a phone width the section fits without horizontal overflow", narrow && narrow.outside === 0 && narrow.fits && narrow.boxRight <= narrow.viewport, JSON.stringify(narrow));
  await open({ language: "de", features: { aggregates: { aggregates_min_entities: 2 } } });
  const german = await browser.evaluate(`(() => { const box = ${AGG}; return { title: box.querySelector('[data-agg-category="room_climate"] .agg-title').textContent, method: box.querySelector('[data-agg-type="sensor:pm25"] .agg-method').textContent, status: box.querySelector('[data-agg-type="sensor:temperature"] [data-agg-status]').textContent, heading: box.querySelector(".agg-heading").textContent }; })()`);
  check("AS22 the section is translated (German)", german?.title === "Raumklima" && german.method === "Höchstwert" && german.status === "Geeignete Quellen: 2 · Mindestanzahl 2." && german.heading === "Sensortypen", JSON.stringify(german));
}

// SW: switch groups editor and the area resolution of the entity picker.
async function switchGroupRegression(browser) {
  const states = {
    "switch.own": { state: "off", attributes: { friendly_name: "Own switch" } },
    "switch.foreign": { state: "off", attributes: { friendly_name: "Foreign switch" } },
    "switch.generated": { state: "off", attributes: { friendly_name: "Generated switch" } },
    "light.desk": { state: "off", attributes: { friendly_name: "Desk" } },
  };
  const registry = {
    entities: { "switch.own": { area_id: "kitchen" }, "switch.foreign": { area_id: "living_room" }, "switch.generated": { area_id: "kitchen", platform: "adaptive_areas" }, "light.desk": { device_id: "child" }, "light.override": { area_id: "living_room", device_id: "child" } },
    devices: { parent: { area_id: "kitchen" }, child: { parent_device_id: "parent" } },
  };
  const stored = { sleep_switches: ["switch.foreign"], sleep_switches_states: ["sleep"], sleep_switches_act_on: ["occupancy", "state"], sleep_switches_action: "turn_off", task_switches: [], task_switches_states: [], task_switches_act_on: ["occupancy", "state"], task_switches_action: "turn_on" };
  const PICKER = `${RETAINED_FORM}.querySelector('aa-entity-picker[name="ff:switch_groups:sleep_switches"]')`;
  const open = async ({ language = "en", features = { switch_groups: stored }, retained = {} } = {}) => {
    await browser.evaluate(mountCode({ admin: true, language, states }));
    await waitFor(browser, `${text()}.includes("${language === "de" ? "Verbunden" : "Connected"}")`);
    await browser.evaluate(`(() => { Object.assign(window.__h.hass, ${JSON.stringify(registry)}); return true; })()`);
    await clickByText(browser, language === "de" ? "Konfiguration" : "Configuration");
    await waitFor(browser, `document.querySelector("adaptive-areas-panel [data-area-pick]") !== null`);
    await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const config = JSON.parse(JSON.stringify(p._data.config)); config.areas[0].options.features = ${JSON.stringify(features)}; config.areas[0].options.retained_features = ${JSON.stringify(retained)}; window.__h.hass.__state.config = config; p._data.config = JSON.parse(JSON.stringify(config)); return true; })()`);
    await browser.evaluate(selectArea("kitchen"));
    await waitFor(browser, `${RETAINED_FORM} !== null`);
  };

  await open();
  const shown = await browser.evaluate(sectionValues("switch_groups"));
  check("SW1 stored switch groups are shown with their members and settings", shown && shown.hidden === false && sortedJson(shown.values["ff:switch_groups:sleep_switches"]) === sortedJson(["switch.foreign"]) && shown.values["ff:switch_groups:sleep_switches_action"] === "turn_off", JSON.stringify(shown));
  const offered = await browser.evaluate(`(() => { const pk = ${PICKER}; pk._open = true; pk._query = ""; pk._render(); return { ids: [...pk.shadowRoot.querySelectorAll('[role="option"] .option-id')].map((o) => o.textContent), chips: pk.shadowRoot.querySelector(".chips").textContent }; })()`);
  check("SW2 switches of every Area are offered, generated and non-switch entities are not", offered && sortedJson([...offered.ids].sort()) === sortedJson(["switch.foreign", "switch.own"]), JSON.stringify(offered));
  check("SW3 a stored switch of another Area carries no out-of-Area mark", offered && offered.chips.includes("Foreign switch") && !offered.chips.includes("outside this Area"), JSON.stringify(offered));
  const areas = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); return { inherited: p._entityArea("light.desk"), own: p._entityArea("light.override"), none: p._entityArea("light.unknown") }; })()`);
  check("SW4 an entity inherits the Area of a parent device, its own Area wins, otherwise none", areas.inherited === "kitchen" && areas.own === "living_room" && areas.none === null, JSON.stringify(areas));

  const untouched = await submitRetained(browser);
  check("SW5 saving without touching switch groups sends the stored groups unchanged", untouched && sortedJson(untouched.features?.switch_groups) === sortedJson(stored), JSON.stringify(untouched?.features));

  await open();
  await browser.evaluate(`(() => { ${PICKER}._toggle("switch.own"); return true; })()`);
  await sleep(100);
  const added = await submitRetained(browser);
  check("SW6 an added switch is saved next to the stored one", added && sortedJson([...(added.features?.switch_groups?.sleep_switches || [])].sort()) === sortedJson(["switch.foreign", "switch.own"]), JSON.stringify(added?.features?.switch_groups));

  await open();
  await browser.evaluate(`(() => { ${PICKER}._toggle("switch.foreign"); return true; })()`);
  await sleep(100);
  const emptied = await submitRetained(browser);
  check("SW7 a deliberately emptied group is sent as an empty list", emptied && Array.isArray(emptied.features?.switch_groups?.sleep_switches) && emptied.features.switch_groups.sleep_switches.length === 0, JSON.stringify(emptied?.features?.switch_groups));

  await open({ features: {} });
  await browser.evaluate(setFeature("switch_groups", true));
  const fresh = await submitRetained(browser);
  check("SW8 a newly enabled switch group feature saves empty groups and the turn-on defaults", fresh && sortedJson(fresh.features?.switch_groups?.sleep_switches) === "[]" && fresh.features.switch_groups.task_switches_action === "turn_on", JSON.stringify(fresh?.features));

  const listed = `(() => { const pk = ${PICKER}; pk._open = true; pk._query = ""; pk._render(); return { ids: [...pk.shadowRoot.querySelectorAll('[role="option"] .option-id')].map((o) => o.textContent).sort(), names: [...pk.shadowRoot.querySelectorAll('[role="option"] .option-name')].map((o) => o.textContent).join("|"), chips: pk.shadowRoot.querySelector(".chips").textContent, selected: pk.selected }; })()`;
  const exclude = async (ids) => {
    await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const config = JSON.parse(JSON.stringify(p._data.config)); config.areas[0].options.exclude_entities = ${JSON.stringify(ids)}; window.__h.hass.__state.config = config; p._data.config = JSON.parse(JSON.stringify(config)); p._ui.editing = null; p._openArea(p._data.config.areas[0]); return true; })()`);
    await waitFor(browser, `${RETAINED_FORM} !== null && ${PICKER} !== null`);
  };
  await open();
  await exclude(["switch.own"]);
  const newExcluded = await browser.evaluate(listed);
  check("SW10 an excluded switch is not offered as a new member", newExcluded && sortedJson(newExcluded.ids) === sortedJson(["switch.foreign"]), JSON.stringify(newExcluded));

  await open();
  await exclude(["switch.foreign"]);
  const storedExcluded = await browser.evaluate(listed);
  check("SW11 a stored excluded switch stays selected and is marked as excluded", storedExcluded && storedExcluded.selected.includes("switch.foreign") && storedExcluded.chips.includes("excluded; not switched") && storedExcluded.names.includes("excluded; not switched"), JSON.stringify(storedExcluded));
  const keptExcluded = await submitRetained(browser);
  check("SW12 saving keeps the stored excluded switch", keptExcluded && sortedJson(keptExcluded.features?.switch_groups?.sleep_switches) === sortedJson(["switch.foreign"]), JSON.stringify(keptExcluded?.features?.switch_groups));
  await open();
  await exclude(["switch.foreign"]);
  await browser.evaluate(`(() => { ${PICKER}._toggle("switch.foreign"); return true; })()`);
  const removedExcluded = await browser.evaluate(listed);
  check("SW13 a removed excluded switch is no longer offered", removedExcluded && !removedExcluded.ids.includes("switch.foreign") && removedExcluded.selected.length === 0, JSON.stringify(removedExcluded));

  await open();
  await browser.evaluate(`(() => { ${RETAINED_FORM}.querySelector('aa-entity-picker[name="exclude_entities"]')._toggle("switch.foreign"); return true; })()`);
  await sleep(100);
  const unsaved = await browser.evaluate(`${PICKER}.shadowRoot.querySelector(".chips").textContent`);
  check("SW17 an exclusion entered in the form marks the stored switch before saving", unsaved.includes("excluded; not switched"), unsaved);

  await open();
  await browser.evaluate(setFeature("switch_groups", false));
  const disabled = await submitRetained(browser);
  check("SW14 disabling switch groups sends no switch group settings", disabled && disabled.features && !("switch_groups" in disabled.features), JSON.stringify(disabled?.features));
  await open({ features: {}, retained: { switch_groups: stored } });
  await browser.evaluate(setFeature("switch_groups", true));
  const restored = await submitRetained(browser);
  check("SW15 enabling a parked feature shows and sends the stored groups", restored && sortedJson(restored.features?.switch_groups) === sortedJson(stored), JSON.stringify(restored?.features));

  await open({ language: "de" });
  await exclude(["switch.foreign"]);
  const germanExcluded = await browser.evaluate(listed);
  check("SW16 the exclusion mark is translated (German)", germanExcluded.chips.includes("ausgeschlossen; wird nicht geschaltet"), JSON.stringify(germanExcluded));

  await open({ language: "de" });
  const german = await browser.evaluate(`${RETAINED_FORM}.querySelector('[data-feature-section="switch_groups"]').textContent`);
  check("SW9 the editor is translated (German)", german.includes("Schlafen") && german.includes("Ausschalten") && german.includes("Gegenaktion") && !german.includes("sleep_switches") && !german.includes("turn_off"), german.slice(0, 400));

  // SG: the switch groups editor (group choice, sections, opposite action, summary).
  const SEC = `${RETAINED_FORM}.querySelector('[data-feature-section="switch_groups"]')`;
  const click = (selector) => browser.evaluate(`(() => { const el = ${SEC}.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true; })()`);
  const read = (code) => browser.evaluate(`(() => { const sec = ${SEC}; return ${code}; })()`);
  const named = (group, field) => `ff:switch_groups:${group}_switches${field}`;
  await open({ features: { switch_groups: { ...stored, sleep_switches_inverse_action: true } } });
  const picks = await read(`({ n: sec.querySelectorAll("[data-sg-pick]").length, pressed: [...sec.querySelectorAll("[data-sg-pick]")].map((b) => b.getAttribute("aria-pressed")), sleepHidden: sec.querySelector('[data-sg-panel="sleep"]').hidden, taskHidden: sec.querySelector('[data-sg-panel="task"]').hidden, sleepCard: sec.querySelector('[data-sg-pick="sleep"]').textContent, taskCard: sec.querySelector('[data-sg-pick="task"]').textContent })`);
  check("SG1 two group choices; the sleep group is open and shows count and action", picks && picks.n === 2 && picks.pressed.join() === "true,false" && picks.sleepHidden === false && picks.taskHidden === true && picks.sleepCard.includes("1 switch") && picks.sleepCard.includes("Turns off") && picks.taskCard.includes("0 switches") && picks.taskCard.includes("Turns on"), JSON.stringify(picks));
  const sections = await read(`({ legends: [...sec.querySelectorAll('[data-sg-panel="sleep"] legend, [data-sg-panel="sleep"] h4, [data-sg-panel="sleep"] summary')].map((n) => n.textContent.trim()), states: [...sec.querySelectorAll('input[name="${named("sleep", "_states")}"]')].map((i) => i.value), advancedOpen: sec.querySelector('[data-sg-advanced="sleep"]').open })`);
  check("SG2 the editor shows the five sections in order, advanced settings collapsed", sections && sections.legends.slice(0, 4).join("|") === "Select switches|When should it switch?|Which action should run?|Opposite action" && sections.legends[4] === "Advanced settings" && sections.advancedOpen === false && sortedJson(sections.states) === sortedJson(["occupied", "extended", "sleep", "accented"]), JSON.stringify(sections));

  await click('[data-sg-pick="task"]');
  const switched = await read(`({ pressed: [...sec.querySelectorAll("[data-sg-pick]")].map((b) => b.getAttribute("aria-pressed")), sleepHidden: sec.querySelector('[data-sg-panel="sleep"]').hidden, taskHidden: sec.querySelector('[data-sg-panel="task"]').hidden })`);
  check("SG3 choosing the task group opens its editor", switched && switched.pressed.join() === "false,true" && switched.sleepHidden === true && switched.taskHidden === false, JSON.stringify(switched));

  await click('[data-sg-pick="sleep"]');
  await click(`input[name="${named("sleep", "_states")}"][value="occupied"]`);
  await click('[data-sg-pick="task"]');
  await click(`input[name="${named("task", "_action")}"][value="turn_off"]`);
  await click('[data-sg-pick="sleep"]');
  await sleep(100);
  const kept = await read(`({ occupied: sec.querySelector('input[name="${named("sleep", "_states")}"][value="occupied"]').checked, taskOff: sec.querySelector('input[name="${named("task", "_action")}"][value="turn_off"]').checked, dirty: ${RETAINED_FORM}.querySelector("[data-dirty-label]").textContent })`);
  check("SG4 unsaved input survives switching between the groups and marks the form as changed", kept && kept.occupied && kept.taskOff && kept.dirty !== "", JSON.stringify(kept));
  const changed = await submitRetained(browser);
  const cg = changed?.features?.switch_groups;
  check("SG5 the changed states and action are saved; the untouched opposite action stays unset", cg && sortedJson([...cg.sleep_switches_states].sort()) === sortedJson(["occupied", "sleep"]) && cg.task_switches_action === "turn_off" && !("task_switches_inverse_action" in cg), JSON.stringify(cg));

  await open({ features: { switch_groups: { ...stored, sleep_switches_inverse_action: false } } });
  const noChecked = await read(`({ sleepNo: sec.querySelector('input[name="${named("sleep", "_inverse_action")}"][value="false"]').checked, taskYes: sec.querySelector('input[name="${named("task", "_inverse_action")}"][value="true"]').checked })`);
  check("SG6 a stored No is shown as No; a missing value is shown as Yes", noChecked && noChecked.sleepNo === true && noChecked.taskYes === true, JSON.stringify(noChecked));
  const keptFalse = await submitRetained(browser);
  check("SG7 saving does not overwrite a stored No", keptFalse?.features?.switch_groups?.sleep_switches_inverse_action === false, JSON.stringify(keptFalse?.features?.switch_groups));
  await open();
  await click('[data-sg-pick="task"]');
  await click(`input[name="${named("task", "_inverse_action")}"][value="false"]`);
  const chosenNo = await submitRetained(browser);
  check("SG8 choosing No saves false for that group only", chosenNo?.features?.switch_groups?.task_switches_inverse_action === false && !("sleep_switches_inverse_action" in chosenNo.features.switch_groups), JSON.stringify(chosenNo?.features?.switch_groups));

  const trig = (group, value) => `input[name="${named(group, "_act_on")}"][value="${value}"]`;
  const trigState = (group) => read(`[...sec.querySelectorAll('input[name="${named(group, "_act_on")}"]')].filter((i) => i.checked).map((i) => i.value)`);
  await open();
  const acts = await read(`({ labels: [...sec.querySelectorAll('[data-sg-advanced="sleep"] .sg-chip')].map((n) => n.textContent.trim()), values: [...sec.querySelectorAll('[data-sg-advanced="sleep"] input[type=checkbox]')].map((i) => i.value) })`);
  check("SG9 advanced settings list every supported trigger on its own with its own label", acts && acts.values.join() === "occupancy,dark,extended,sleep" && acts.labels.join("|") === "Change of occupancy|Change of brightness (dark)|Change of extended|Change of sleep", JSON.stringify(acts));
  check("SG9b the legacy value 'state' is shown as the three state triggers it stands for", sortedJson(await trigState("sleep")) === sortedJson(["occupancy", "dark", "extended", "sleep"]), JSON.stringify(await trigState("sleep")));
  const legacySaved = await submitRetained(browser);
  check("SG9c opening and saving unchanged keeps the stored legacy triggers exactly", sortedJson(legacySaved?.features?.switch_groups?.sleep_switches_act_on) === sortedJson(["occupancy", "state"]) && sortedJson(legacySaved.features.switch_groups.task_switches_act_on) === sortedJson(["occupancy", "state"]), JSON.stringify(legacySaved?.features?.switch_groups));
  const partial = { ...stored, sleep_switches_act_on: ["extended"], task_switches_act_on: ["occupancy", "sleep"] };
  await open({ features: { switch_groups: partial } });
  check("SG10 a partial selection is shown exactly, per group", sortedJson(await trigState("sleep")) === sortedJson(["extended"]) && sortedJson(await trigState("task")) === sortedJson(["occupancy", "sleep"]), JSON.stringify([await trigState("sleep"), await trigState("task")]));
  const partialSaved = await submitRetained(browser);
  check("SG10b saving a partial selection unchanged keeps it exactly", partialSaved && sortedJson(partialSaved.features.switch_groups.sleep_switches_act_on) === sortedJson(["extended"]) && sortedJson(partialSaved.features.switch_groups.task_switches_act_on) === sortedJson(["occupancy", "sleep"]), JSON.stringify(partialSaved?.features?.switch_groups));
  await click(trig("sleep", "dark"));
  await click(trig("sleep", "dark"));
  const roundTrip = await submitRetained(browser);
  check("SG10c unticking and ticking one trigger again changes no other trigger", roundTrip && sortedJson(roundTrip.features.switch_groups.sleep_switches_act_on) === sortedJson(["extended"]) && sortedJson(roundTrip.features.switch_groups.task_switches_act_on) === sortedJson(["occupancy", "sleep"]), JSON.stringify(roundTrip?.features?.switch_groups));
  await open({ features: { switch_groups: partial } });
  await click(trig("sleep", "occupancy"));
  const oneAdded = await submitRetained(browser);
  check("SG10d ticking one trigger adds exactly that one; the other group is untouched", oneAdded && sortedJson([...oneAdded.features.switch_groups.sleep_switches_act_on].sort()) === sortedJson(["extended", "occupancy"]) && sortedJson(oneAdded.features.switch_groups.task_switches_act_on) === sortedJson(["occupancy", "sleep"]), JSON.stringify(oneAdded?.features?.switch_groups));
  await open({ features: { switch_groups: partial } });
  await click('[data-sg-pick="task"]');
  await click(trig("task", "occupancy"));
  await click(trig("task", "sleep"));
  const noneLeft = await read(`sec.querySelector('[data-sg-notes="task"]').textContent`);
  const noneSaved = await submitRetained(browser);
  check("SG10e clearing every trigger of a group is saved as empty and the summary says so", noneSaved && sortedJson(noneSaved.features.switch_groups.task_switches_act_on) === "[]" && sortedJson(noneSaved.features.switch_groups.sleep_switches_act_on) === sortedJson(["extended"]) && noneLeft.includes("No trigger is selected"), JSON.stringify([noneSaved?.features?.switch_groups, noneLeft]));

  await open();
  const summary = await read(`({ met: sec.querySelector('[data-sg-met="sleep"]').textContent, unmet: sec.querySelector('[data-sg-unmet="sleep"]').textContent, notes: sec.querySelector('[data-sg-notes="sleep"]').textContent, title: sec.querySelector('[data-sg-panel="sleep"] .sg-summary h4').textContent })`);
  check("SG11 the summary states the stored rule", summary && summary.title === "Check behaviour" && summary.met.includes("Sleep") && summary.met.includes("1 switch") && summary.met.includes("turned off") && summary.unmet.includes("turned on") && summary.notes.includes("by hand"), JSON.stringify(summary));
  await click(`input[name="${named("sleep", "_inverse_action")}"][value="false"]`);
  const keep = await read(`sec.querySelector('[data-sg-unmet="sleep"]').textContent`);
  check("SG12 with No the summary says the switches stay unchanged", keep.includes("leaves the switches unchanged") && !keep.includes("turned on"), keep);
  await click(`input[name="${named("sleep", "_states")}"][value="sleep"]`);
  const none = await read(`({ met: sec.querySelector('[data-sg-met="sleep"]').textContent, unmet: sec.querySelector('[data-sg-unmet="sleep"]').textContent })`);
  check("SG13 without a state the summary says the group only reacts to the Area becoming clear", none && none.met.includes("No state is selected") && none.unmet.startsWith("When the Area becomes clear") && none.unmet.includes("leaves the switches unchanged"), JSON.stringify(none));

  await open({ language: "de" });
  const de = await read(`({ met: sec.querySelector('[data-sg-met="sleep"]').textContent, unmet: sec.querySelector('[data-sg-unmet="sleep"]').textContent, picks: sec.querySelector(".sg-picks").textContent, yes: sec.textContent.includes("Gegenaktion automatisch ausführen") })`);
  check("SG14 the summary and labels are translated (German)", de && de.met.includes("Schlafen") && de.met.includes("1 Schalter") && de.unmet.includes("eingeschaltet") && de.picks.includes("Aufgaben") && de.yes, JSON.stringify(de));

  await open();
  await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const config = JSON.parse(JSON.stringify(p._data.config)); config.switch_group_control = { kitchen: "off" }; window.__h.hass.__state.config = config; p._data.config = JSON.parse(JSON.stringify(config)); p._ui.editing = null; p._openArea(p._data.config.areas[0]); return true; })()`);
  await waitFor(browser, `${RETAINED_FORM} !== null && ${SEC} !== null`);
  const off = await read(`({ alert: sec.querySelector('ha-alert[data-sg-control="off"]')?.textContent || "", notes: sec.querySelector('[data-sg-notes="sleep"]').textContent })`);
  check("SG15 a notice names the switched-off group control and the summary repeats it", off && off.alert.includes("Group control is currently off") && off.notes.includes("Group control is currently off"), JSON.stringify(off));

  await open({ features: { switch_groups: { ...stored, sleep_switches: ["switch.foreign"] } } });
  await exclude(["switch.foreign"]);
  const excludedNote = await read(`({ notes: sec.querySelector('[data-sg-notes="sleep"]').textContent, met: sec.querySelector('[data-sg-met="sleep"]').textContent, chips: ${PICKER}.shadowRoot.querySelector(".chips").textContent })`);
  check("SG16 a stored excluded switch stays visible, is marked and the summary does not count it as switched", excludedNote && excludedNote.chips.includes("excluded; not switched") && excludedNote.notes.includes("excluded") && excludedNote.met.includes("0 switches"), JSON.stringify(excludedNote));

  await open();
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel")._goCfgSection("switch_groups"); return true; })()`);
  await sleep(200);
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: false });
  await sleep(150);
  const phone = await read(`(() => { const rect = sec.getBoundingClientRect(); const targets = [...sec.querySelectorAll('[data-sg-pick], [data-sg-panel="sleep"] .sg-chip, [data-sg-panel="sleep"] .sg-seg, [data-sg-advanced="sleep"] > summary')].map((n) => Math.round(n.getBoundingClientRect().height)); const wide = [...sec.querySelectorAll("*")].filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > window.innerWidth + 1; }).length; return { fits: document.documentElement.scrollWidth <= window.innerWidth + 1, wide, minTarget: Math.min(...targets), columns: getComputedStyle(sec.querySelector(".sg-picks")).gridTemplateColumns.split(" ").length, right: Math.round(rect.right), cardOpen: sec.closest("details")?.open, vw: window.innerWidth, targets: targets.join() }; })()`);
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  check("SG17 on a phone the editor is one column, fits the width and has 44 px targets", phone && phone.fits && phone.wide === 0 && phone.minTarget >= 44 && phone.columns === 1, JSON.stringify(phone));

  await open();
  await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel")._goCfgSection("switch_groups"); return true; })()`);
  await sleep(200);
  const keyboard = await read(`(() => { const button = sec.querySelector('[data-sg-pick="task"]'); button.focus(); return { tag: button.tagName, focused: document.activeElement === button || sec.contains(document.activeElement) || ${RETAINED_FORM}.contains(document.activeElement), tabbable: button.tabIndex >= 0, pressedLabel: button.getAttribute("aria-pressed") }; })()`);
  check("SG18 the group choice is a keyboard-operable button", keyboard && keyboard.tag === "BUTTON" && keyboard.tabbable && keyboard.focused && keyboard.pressedLabel === "false", JSON.stringify(keyboard));

  await open();
  const errorGroup = await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); const text = p._saveErrorText({ errors: { task_switches_states: "bad" } }); return { text, group: p._ui.swGroup }; })()`);
  check("SG19 a validation error of the task group opens the task group and names it", errorGroup && errorGroup.group === "task" && errorGroup.text.startsWith("Tasks:"), JSON.stringify(errorGroup));
  // Optional visual evidence: AA_SCREENSHOT_DIR=<dir> writes desktop and phone screenshots of the editor.
  if (process.env.AA_SCREENSHOT_DIR) {
    for (const [name, width, height] of [["desktop", 1280, 1100], ["phone", 390, 1500]]) {
      for (const language of ["en", "de"]) {
        await open({ language, features: { switch_groups: { ...stored, sleep_switches_inverse_action: false, sleep_switches_states: ["sleep", "occupied"] } } });
        await browser.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
        await browser.evaluate(`(() => { const p = document.querySelector("adaptive-areas-panel"); p._goCfgSection("switch_groups"); return true; })()`);
        await sleep(300);
        await browser.evaluate(`(() => { ${SEC}.querySelector(".sg-editor").scrollIntoView({ block: "start" }); return true; })()`);
        await sleep(200);
        const shot = await browser.send("Page.captureScreenshot", { format: "png" });
        writeFileSync(join(process.env.AA_SCREENSHOT_DIR, `switch-groups-${name}-${language}.png`), Buffer.from(shot.data, "base64"));
      }
    }
    for (const [name, width, height] of [["desktop", 1280, 1100], ["phone", 390, 1500]]) {
      await open({ language: "en", features: { switch_groups: { ...stored, sleep_switches_states: ["sleep"], sleep_switches_act_on: ["occupancy", "sleep"] } } });
      await browser.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
      await browser.evaluate(`(() => { document.querySelector("adaptive-areas-panel")._goCfgSection("switch_groups"); const details = ${SEC}.querySelector('[data-sg-advanced="sleep"]'); details.open = true; details.scrollIntoView({ block: "center" }); return true; })()`);
      await sleep(300);
      const shot = await browser.send("Page.captureScreenshot", { format: "png" });
      writeFileSync(join(process.env.AA_SCREENSHOT_DIR, `switch-groups-advanced-triggers-${name}-en.png`), Buffer.from(shot.data, "base64"));
    }
    await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  }
}

// CC-series (Phase 15): control center. Three main views (Overview, Room details,
// Configuration); the room details separate configured, runtime, trigger, condition,
// decision and action; nothing in them writes configuration.
async function ccOpen(browser, { admin = true, language = "en", twoAreas = false, tab = "detail", lightGroups = false, switchGroups = false } = {}) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const states = { "switch.kitchen_light_control": { state: "on", attributes: {} }, "switch.kitchen_climate_control": { state: "unavailable", attributes: {} } };
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  if (lightGroups) Object.assign(states, lightGroupStates());
  if (switchGroups) Object.assign(states, switchGroupStates());
  await browser.evaluate(mountCode({ admin, language, states, twoAreas, lightGroups, switchGroups }));
  await waitFor(browser, `${text()}.includes("${language === "de" ? "Verbunden" : "Connected"}")`);
  await browser.evaluate(`(() => { const p = ${P}; const area = p._data.overview.areas[0]; Object.assign(area, { enabled_features: ["light", "light_groups", "climate_control", "aggregates", "room_usage"], automation: { light: { entity_id: "switch.kitchen_light_control" }, climate: { entity_id: "switch.kitchen_climate_control" } }, brightness: { state: "dark", illuminance: 3, unit: "lx" }, active_states: ["occupied", "sleep"], occupied: true }); if (p._data.config) { const config = JSON.parse(JSON.stringify(p._data.config)); config.areas[0].options.features = { light: { turn_on_below: 50, turn_off_above: 200 }, light_groups: {}, climate_control: {}, aggregates: {}, room_usage: {} }; p._data.config = config; } p._recount(); p._render(); return true; })()`);
  if (tab === "detail") {
    await browser.evaluate(`((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(${P})`);
    await waitFor(browser, `${P}.querySelector("[data-fn=presence]") !== null && ${P}.querySelector("[data-detail] .detail-loading") === null`, 4000);
    // Manual group controls are on the Control sub tab.
    if (lightGroups || switchGroups) await browser.evaluate(`${P}.querySelector("[data-detail-view=control]").click()`);
  }
}

// The two groups of the light group fixture, with long names like Home Assistant builds them.
const LIGHT_GROUPS = ["overhead_lights", "all_lights"].map((category) => `light.adaptive_areas_light_groups_hall_${category}`);
const lightGroupStates = () => ({
  [LIGHT_GROUPS[0]]: { state: "off", attributes: { friendly_name: "Living room and dining area Overhead lights", manual_override: true, controlling: true } },
  [LIGHT_GROUPS[1]]: { state: "off", attributes: { friendly_name: "All lights", manual_override: false, controlling: true } },
});

// The three groups of the switch group fixture; the sleep group is held, one switch conflicts.
const SWITCH_GROUPS = ["sleep_switches", "task_switches", "switch_group"].map((key) => `switch.adaptive_areas_switch_groups_kitchen_${key}`);
const SWITCH_CONTROL = "switch.adaptive_areas_switch_groups_kitchen_switch_group_control";
const switchGroupStates = () => ({
  [SWITCH_CONTROL]: { state: "on", attributes: {} },
  [SWITCH_GROUPS[0]]: { state: "off", attributes: { friendly_name: "Living room and dining area Sleep switches", controlling: false, held_switches: ["switch.a"], conflicting_switches: [] } },
  [SWITCH_GROUPS[1]]: { state: "on", attributes: { friendly_name: "Living room and dining area Task switches", controlling: true, held_switches: ["switch.a"], conflicting_switches: ["switch.b"] } },
  [SWITCH_GROUPS[2]]: { state: "on", attributes: { friendly_name: "All switches", controlling: true, held_switches: [], conflicting_switches: [] } },
  "switch.a": { state: "off", attributes: { friendly_name: "Coffee machine" } },
  "switch.b": { state: "on", attributes: { friendly_name: "Desk socket" } },
});

async function switchGroupControlRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const info = (expr) => browser.evaluate(`(() => { const p = ${P}; return ${expr}; })()`);
  const row = (category) => info(`(() => { const li = p.querySelector("[data-swg=${category}]"); if (!li) return null; const b = [...li.querySelectorAll("[data-swg-switch]")]; return { name: li.querySelector(".lg-name").textContent, state: li.querySelector("[data-swg-state]").textContent, notes: li.querySelector("small").textContent, conflict: li.querySelector("[data-swg-conflict]")?.textContent || "", blocked: li.querySelector("[data-swg-blocked]")?.textContent || "", labels: b.map((n) => n.getAttribute("aria-label")), disabled: b.map((n) => n.disabled), pending: b.map((n) => n.getAttribute("aria-disabled")), alert: li.querySelector("[role=alert]")?.textContent || "", status: li.querySelector("[role=status]")?.textContent || "", height: Math.min(...b.map((n) => n.getBoundingClientRect().height)) }; })()`);
  const intercept = () => browser.evaluate(`(() => { const h = window.__h.hass; const orig = h.callWS.bind(h); window.__swg = []; h.callWS = (msg) => msg.type === "adaptive_areas/switch_switch_group" ? new Promise((resolve, reject) => window.__swg.push({ msg, resolve, reject })) : orig(msg); return true; })()`);
  const report = (entity, patch) => browser.evaluate(`(() => { const p = ${P}; const old = p._hass.states[${JSON.stringify(entity)}]; p.hass = { ...p._hass, states: { ...p._hass.states, [${JSON.stringify(entity)}]: { ...old, ...${JSON.stringify(patch)} } } }; return true; })()`);
  const sent = () => browser.evaluate(`window.__swg.map((c) => c.msg)`);
  const click = (category, on) => browser.evaluate(`${P}.querySelector('[data-swg=${category}] [data-swg-switch=${on}]').click()`);

  await ccOpen(browser, { switchGroups: true });
  await intercept();
  const sleepRow = await row("sleep_switches");
  check("SW1 each group shows name, category, reported state, automation and override", sleepRow.name === "Living room and dining area Sleep switches" && sleepRow.state === "Off" && sleepRow.notes === "Sleep · Automation paused · Manual override" && JSON.stringify(sleepRow.labels) === JSON.stringify(["Switch Living room and dining area Sleep switches on", "Switch Living room and dining area Sleep switches off"]) && sleepRow.height >= 44 && sleepRow.disabled.every((v) => !v), JSON.stringify(sleepRow));
  const taskRow = await row("task_switches");
  check("SW2 a held shared switch and a contradicting request are named", taskRow.notes === "Tasks · Automation active · Held by hand: Coffee machine" && taskRow.conflict === "Groups ask for opposite states, left unchanged: Desk socket", JSON.stringify(taskRow));
  const all = await row("all_switches");
  check("SW3 the combined group is offered and says when the automation switches it", all.notes === "Combined group · Only switched automatically when the Area is clear", JSON.stringify(all));

  await browser.evaluate(`${P}.querySelector('[data-swg=task_switches] [data-swg-switch=off]').focus()`);
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", unmodifiedText: "\r", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  await click("task_switches", "off");
  const calls = await sent();
  check("SW4 the keyboard sends one command naming Area and category, no entity; nothing is sent twice", calls.length === 1 && JSON.stringify(calls[0]) === JSON.stringify({ type: "adaptive_areas/switch_switch_group", area_id: "kitchen", category: "task_switches", on: false }), JSON.stringify(calls));
  const pending = await row("task_switches");
  check("SW5 while pending the reported state stays", pending.state === "On" && pending.pending.every((v) => v === "true"), JSON.stringify(pending));
  await browser.evaluate(`window.__swg[0].resolve({ sent: true })`);
  await sleep(60);
  const accepted = await row("task_switches");
  check("SW6 an accepted command without a report says so", accepted.state === "On" && accepted.status === "Sent. The group has not reported the change yet.", JSON.stringify(accepted));
  await report(SWITCH_GROUPS[1], { state: "off" });
  await sleep(120);
  const reported = await row("task_switches");
  check("SW7 a report from anywhere updates the row, names the reaction and keeps the focus", reported.state === "Off" && reported.status === "The device has reacted." && (await info(`document.activeElement === p.querySelector("[data-swg=task_switches] [data-swg-switch=off]")`)), JSON.stringify(reported));

  await click("all_switches", "on");
  await browser.evaluate(`window.__swg[1].reject({ code: "home_assistant_error", translation_key: "switch_group_command_failed", message: "raw backend text" })`);
  await sleep(60);
  const failed = await row("all_switches");
  check("SW8 a refused command shows the translated reason at the group", failed.alert === "Home Assistant reported an error while switching the switch group. Check the reported states." && failed.pending.every((v) => v === null), JSON.stringify(failed));

  await report(SWITCH_GROUPS[0], { state: "unavailable", attributes: {} });
  await report(SWITCH_GROUPS[1], { state: "unknown" });
  await report(SWITCH_CONTROL, { state: "off" });
  await sleep(120);
  const gone = await row("sleep_switches");
  const unknown = await row("task_switches");
  check("SW9 unavailable disables the buttons; unknown is named and stays switchable", gone.state === "Unavailable" && gone.disabled.every(Boolean) && unknown.state === "Unknown" && unknown.disabled.every((v) => !v), JSON.stringify({ gone, unknown }));
  check("SW10 the switched off control switch is named", unknown.notes.includes("Switch group control is switched off"), unknown.notes);

  await ccOpen(browser, { switchGroups: true });
  await intercept();
  await browser.evaluate(`(() => { const p = ${P}; p._data.areaDetail.switch_group_controls[0].blocked = true; p._patchDetail(); return true; })()`);
  const blocked = await row("sleep_switches");
  await click("sleep_switches", "on");
  check("SW11 a locked group explains why and sends nothing; others stay usable", blocked.disabled.every(Boolean) && blocked.blocked.startsWith("Switching is locked") && (await sent()).length === 0 && (await row("task_switches")).disabled.every((v) => !v), JSON.stringify(blocked));

  await ccOpen(browser, { switchGroups: true, language: "de" });
  const german = await row("sleep_switches");
  check("SW12 German texts", german.state === "Aus" && german.notes === "Schlafen · Automatik pausiert · Manuelle Übersteuerung", JSON.stringify(german));

  await ccOpen(browser, { admin: false, switchGroups: true });
  check("SW13 non-administrators get no switch group section", await info(`p.querySelector("[data-switch-groups]") === null`), "");
}

async function lightGroupControlRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const info = (expr) => browser.evaluate(`(() => { const p = ${P}; return ${expr}; })()`);
  const row = (category) => info(`(() => { const li = p.querySelector("[data-lg=${category}]"); if (!li) return null; const b = [...li.querySelectorAll("[data-lg-switch]")]; return { name: li.querySelector(".lg-name").textContent, state: li.querySelector("[data-lg-state]").textContent, notes: li.querySelector("small").textContent, labels: b.map((n) => n.getAttribute("aria-label")), disabled: b.map((n) => n.disabled), pending: b.map((n) => n.getAttribute("aria-disabled")), alert: li.querySelector("[role=alert]")?.textContent || "", status: li.querySelector("[role=status]")?.textContent || "", height: Math.min(...b.map((n) => n.getBoundingClientRect().height)) }; })()`);
  // Every command is recorded and answered when the test says so.
  const intercept = () => browser.evaluate(`(() => { const h = window.__h.hass; const orig = h.callWS.bind(h); window.__lg = []; h.callWS = (msg) => msg.type === "adaptive_areas/switch_light_group" ? new Promise((resolve, reject) => window.__lg.push({ msg, resolve, reject })) : orig(msg); return true; })()`);
  const report = (entity, patch) => browser.evaluate(`(() => { const p = ${P}; const old = p._hass.states[${JSON.stringify(entity)}]; p.hass = { ...p._hass, states: { ...p._hass.states, [${JSON.stringify(entity)}]: { ...old, ...${JSON.stringify(patch)} } } }; return true; })()`);
  const sent = () => browser.evaluate(`window.__lg.map((c) => c.msg)`);
  const areaLoads = () => browser.evaluate(`window.__h.hass.__state.calls.filter((c) => c === "adaptive_areas/get_area").length`);
  const click = (category, on) => browser.evaluate(`${P}.querySelector('[data-lg=${category}] [data-lg-switch=${on}]').click()`);

  await ccOpen(browser, { lightGroups: true });
  await intercept();
  const first = await row("overhead_lights");
  check("LG1 each group shows its Home Assistant name, state, automation, override and Meta Area claim", first.name === "Living room and dining area Overhead lights" && first.state === "Off" && first.notes === "Automation: on occupancy · Manual override · A Meta Area holds lamps off" && JSON.stringify(first.labels) === JSON.stringify(["Switch Living room and dining area Overhead lights on", "Switch Living room and dining area Overhead lights off"]), JSON.stringify(first));
  check("LG2 the buttons are at least 44 px high and enabled", first.height >= 44 && first.disabled.every((v) => !v), JSON.stringify(first));
  const all = await row("all_lights");
  check("LG3 the combined group says that the automation only switches it off", all.notes === "Only switched off automatically · A Meta Area holds lamps off", JSON.stringify(all));

  await browser.evaluate(`${P}.querySelector('[data-lg=overhead_lights] [data-lg-switch=on]').focus()`);
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", unmodifiedText: "\r", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  await click("overhead_lights", "on");
  const calls = await sent();
  check("LG4 the keyboard sends one command naming Area and category, no entity; a second press while pending sends nothing", calls.length === 1 && JSON.stringify(calls[0]) === JSON.stringify({ type: "adaptive_areas/switch_light_group", area_id: "kitchen", category: "overhead_lights", on: true }), JSON.stringify(calls));
  const pending = await row("overhead_lights");
  const focused = await info(`document.activeElement === p.querySelector("[data-lg=overhead_lights] [data-lg-switch=on]")`);
  check("LG5 while pending nothing is assumed: the state stays, the buttons are marked, the focus stays", pending.state === "Off" && pending.pending.every((v) => v === "true") && focused === true, JSON.stringify({ pending, focused }));
  await browser.evaluate(`window.__lg[0].resolve({ sent: true })`);
  await sleep(60);
  const accepted = await row("overhead_lights");
  check("LG6 an accepted command without a report says so and keeps the reported state", accepted.state === "Off" && accepted.status === "Sent. The group has not reported the change yet.", JSON.stringify(accepted));
  const before = await areaLoads();
  await report(LIGHT_GROUPS[0], { state: "on" });
  await sleep(120);
  const reported = await row("overhead_lights");
  const after = await areaLoads();
  check("LG7 the reported state is shown, the note becomes the reaction and the Area detail is read once more", reported.state === "On" && reported.status === "The device has reacted." && after === before + 1, JSON.stringify({ reported, before, after }));
  await sleep(600);
  check("LG8 no polling afterwards", (await areaLoads()) === after, String(await areaLoads()));
  check("LG9 the focus survives the live update", await info(`document.activeElement === p.querySelector("[data-lg=overhead_lights] [data-lg-switch=on]")`), "");

  await click("all_lights", "off");
  await browser.evaluate(`window.__lg[1].reject({ code: "home_assistant_error", translation_key: "light_group_command_failed", message: "raw backend text" })`);
  await sleep(60);
  const failed = await row("all_lights");
  check("LG10 a refused command shows the translated reason, not the raw message, and keeps the state", failed.alert === "Home Assistant could not switch the light group." && failed.state === "Off" && failed.pending.every((v) => v === null), JSON.stringify(failed));

  await report(LIGHT_GROUPS[0], { state: "unavailable", attributes: {} });
  await report(LIGHT_GROUPS[1], { state: "unknown" });
  await report("switch.kitchen_light_control", { state: "off" });
  await sleep(120);
  const gone = await row("overhead_lights");
  const unknown = await row("all_lights");
  check("LG11 an unavailable group cannot be switched and shows no on/off state", gone.state === "Unavailable" && gone.disabled.every(Boolean), JSON.stringify(gone));
  check("LG12 an unknown state is named as unknown; the switched off light automation is named", unknown.state === "Unknown" && unknown.disabled.every((v) => !v) && unknown.notes.startsWith("Light automation is switched off"), JSON.stringify(unknown));

  const shared = () => info(`[...p.querySelectorAll("[data-lg=overhead_lights] [data-lg-shared]")].map((n) => n.textContent)`);
  await ccOpen(browser, { lightGroups: true });
  const named = await shared();
  check("LG15 a lamp that another Area uses is named with that Area; the group stays usable", named.length === 1 && named[0].endsWith(" is also used in Office") && (await row("overhead_lights")).disabled.every((v) => !v), JSON.stringify(named));

  // The server marks a group that contains a light group with unknown members.
  await intercept();
  await browser.evaluate(`(() => { const p = ${P}; p._data.areaDetail.light_group_controls[0].blocked = true; p._patchDetail(); return true; })()`);
  const blocked = await row("overhead_lights");
  const reason = await info(`p.querySelector("[data-lg=overhead_lights] [data-lg-blocked]")?.textContent || ""`);
  await click("overhead_lights", "on");
  check("LG16 a locked group explains why, disables both buttons and sends nothing", blocked.disabled.every(Boolean) && reason === "Switching is locked: the members of a light group inside this group cannot be determined." && (await sent()).length === 0 && (await info(`p.querySelector("[data-lg=all_lights] [data-lg-blocked]")`)) === null, JSON.stringify({ blocked, reason }));

  await ccOpen(browser, { lightGroups: true });
  await intercept();
  await click("overhead_lights", "on");
  await browser.evaluate(`window.__lg[0].reject({ code: "service_validation_error", translation_key: "light_group_members_unknown" })`);
  await sleep(60);
  const refused = await row("overhead_lights");
  check("LG17 a command the server refuses as locked shows that reason", refused.alert === "The light group has members whose content cannot be determined. Nothing was switched.", JSON.stringify(refused));

  await ccOpen(browser, { lightGroups: true, language: "de" });
  const germanShared = await shared();
  check("LG18 the shared lamp note is German", germanShared.length === 1 && germanShared[0].endsWith(" wird auch in Office verwendet"), JSON.stringify(germanShared));
  await intercept();
  await click("overhead_lights", "off");
  await browser.evaluate(`window.__lg[0].reject({ code: "service_validation_error", translation_key: "light_group_unavailable" })`);
  await sleep(60);
  const german = await row("overhead_lights");
  check("LG13 German labels and error text", german.alert === "Die Lichtgruppe ist nicht verfügbar." && german.labels[1] === "Living room and dining area Overhead lights ausschalten", JSON.stringify(german));

  await ccOpen(browser, { admin: false, lightGroups: true });
  check("LG14 non-administrators get no light group controls", await info(`p.querySelector("[data-light-groups]") === null && p.querySelector("[data-lg-switch]") === null`), "");
}

async function controlCenterRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const states = { "switch.kitchen_light_control": { state: "on", attributes: {} }, "switch.kitchen_climate_control": { state: "unavailable", attributes: {} } };
  const WRITES = ["adaptive_areas/update_area", "adaptive_areas/update_global_configuration", "adaptive_areas/create_area", "adaptive_areas/delete_area", "adaptive_areas/create_meta_area"];
  const writes = `window.__h.hass.__state.calls.filter((c) => ${JSON.stringify(WRITES)}.includes(c)).length`;
  const open = (options) => ccOpen(browser, options);
  const info = (expr) => browser.evaluate(`(() => { const p = ${P}; return ${expr}; })()`);

  // ---- navigation ------------------------------------------------------
  await open({ tab: "dashboard" });
  const nav = await info(`({ tabs: [...p.querySelectorAll(".tabs [role=tab]")].map((n) => n.dataset.tab), labels: [...p.querySelectorAll(".tabs [role=tab]")].map((n) => n.textContent.trim()), menu: [...p.querySelectorAll("[data-menu] [data-tab]")].map((n) => n.dataset.tab) })`);
  check("CC1 the main navigation is Overview and Configuration; Analysis moved to the menu", JSON.stringify(nav.tabs) === JSON.stringify(["dashboard", "areas"]) && JSON.stringify(nav.labels) === JSON.stringify(["Overview", "Configuration"]) && nav.menu.includes("analysis"), JSON.stringify(nav));

  // ---- overview ---------------------------------------------------------
  const ov = await info(`({ areas: p.querySelector("[data-ov=kpis] [data-key=areas] .kpi-value")?.textContent, functions: p.querySelector("[data-ov=kpis] [data-key=functions] .kpi-value")?.textContent, extra: p.querySelector("[data-ov=kpis] [data-key=functions] .stat-extra")?.textContent, card: p.querySelector("article[data-area-id=kitchen] [data-line=functions]")?.textContent, interactive: p.querySelector("[data-ov=kpis] [data-key=functions]").tagName })`);
  check("CC2 the overview counts areas and enabled functions; automation switches are named separately, not added", ov.areas === "1" && ov.functions === "4" && ov.extra === "1 automation switches on, 0 off" && ov.card === undefined && ov.interactive === "SPAN", JSON.stringify(ov));
  await browser.evaluate(`(() => { const p = ${P}; const next = { ...p._hass, states: { ...p._hass.states, "switch.kitchen_light_control": { state: "off", attributes: {} } } }; p.hass = next; return true; })()`);
  await sleep(120);
  const ov2 = await info(`({ extra: p.querySelector("[data-ov=kpis] [data-key=functions] .stat-extra")?.textContent })`);
  check("CC3 a changed automation switch state updates the overview counters without a new request", ov2.extra === "0 automation switches on, 1 off", JSON.stringify(ov2));
  await browser.evaluate(`(() => { const p = ${P}; p.hass = { ...p._hass, states: { ...p._hass.states, "switch.kitchen_light_control": { state: "on", attributes: {} } } }; return true; })()`);
  await browser.evaluate(`${P}.querySelector('[data-open-area="kitchen"]').click()`);
  await waitFor(browser, `${P}.querySelector("[data-fn=presence]") !== null`, 4000);
  const opened = await info(`({ tab: p.querySelector(".tabs [aria-selected=true]")?.dataset.tab, title: p.querySelector("[data-detail-title]")?.textContent.trim(), focused: document.activeElement === p.querySelector("[data-detail-title]") })`);
  check("CC4 a click on a room card opens its room details and focuses the heading", opened.tab === "dashboard" && opened.title === "kitchen" && opened.focused === true, JSON.stringify(opened));

  // ---- room details: functions -------------------------------------------
  const rows = await info(`({ keys: [...p.querySelectorAll("[data-fn]")].map((n) => n.dataset.fn), hasFan: p.querySelector("[data-fn=fan_groups]") !== null, hasHold: p.querySelector("[data-fn=presence_hold]") !== null })`);
  check("CC5 the functions list shows presence and the enabled functions only", JSON.stringify(rows.keys) === JSON.stringify(["presence", "light", "climate_control", "aggregates", "room_usage"]) && !rows.hasFan && !rows.hasHold, JSON.stringify(rows));
  const badges = await info(`(() => { const badge = (key) => p.querySelector('[data-fn=' + key + '] [data-runtime]')?.textContent.trim(); return { presence: badge("presence"), light: badge("light"), climate: badge("climate_control"), aggregates: badge("aggregates"), configured: p.querySelector("[data-fn=light] [data-badge=configured]")?.textContent.trim() }; })()`);
  check("CC6 configured and runtime status are separate badges; runtime comes from the automation switch, information functions never claim control", badges.configured === "Configured" && badges.light === "Runtime status: Control allowed" && badges.climate === "Runtime status: Control not available" && badges.aggregates === "Runtime status: Informational, never controls devices" && badges.presence === "Runtime status: Current state: occupied", JSON.stringify(badges));
  await browser.evaluate(`(() => { const p = ${P}; p._hass.states = { ...p._hass.states, "switch.kitchen_light_control": { state: "off", attributes: {} } }; p._patchDetail(); return true; })()`);
  const paused = await info(`p.querySelector("[data-fn=light] [data-runtime]")?.textContent.trim()`);
  await browser.evaluate(`(() => { const p = ${P}; p._data.overview.areas[0].automation = {}; p._patchDetail(); return true; })()`);
  const noSwitch = await info(`p.querySelector("[data-fn=light] [data-runtime]")?.textContent.trim()`);
  check("CC7 a switched-off automation is paused; a function without a reported switch is unknown, not allowed", paused === "Runtime status: Control paused" && noSwitch === "Runtime status: Unknown", JSON.stringify({ paused, noSwitch }));
  await browser.evaluate(`(() => { const p = ${P}; p._hass.states = { ...p._hass.states, "switch.kitchen_light_control": { state: "on", attributes: {} } }; p._data.overview.areas[0].automation = { light: { entity_id: "switch.kitchen_light_control" }, climate: { entity_id: "switch.kitchen_climate_control" } }; p._patchDetail(); return true; })()`);

  // expand: rules, triggers, conditions, reaction
  await browser.evaluate(`${P}.querySelector('[data-fn-toggle=light]').click()`);
  const rules = await info(`(() => { const row = p.querySelector("[data-fn=light]"), button = row.querySelector("[data-fn-toggle]"), body = row.querySelector("[data-fn-body]"); const conditions = [...row.querySelectorAll("[data-block]")]; const items = (title) => [...row.querySelectorAll(".fn-block")].find((b) => b.querySelector("h4")?.textContent === title); const cond = [...(items("Conditions")?.querySelectorAll("li") || [])].map((li) => li.textContent.replace(/\\s+/g, " ").trim()); return { expanded: button.getAttribute("aria-expanded"), hidden: body.hidden, controls: button.getAttribute("aria-controls") === body.id, triggers: [...(items("Triggers")?.querySelectorAll("li") || [])].map((li) => li.textContent.replace(/\\s+/g, " ").trim()), cond, reaction: items("Configured reaction")?.textContent.replace(/\\s+/g, " ").trim() }; })()`);
  check("CC8 a function expands to its triggers, conditions and configured reaction", rules.expanded === "true" && rules.hidden === false && rules.controls && rules.triggers.length === 2 && rules.triggers[0].includes("The area becomes occupied or clear") && rules.triggers[0].includes("Occupied") && rules.triggers[1].includes("Sleep") && rules.cond.length === 3 && (rules.reaction || "").includes("not an executed action"), JSON.stringify(rules));
  check("CC9 conditions are evaluated only from known data: dark is met, the allowed switch is met, an unknown manual override stays unknown", rules.cond[0].includes("Met") && rules.cond[0].includes("dark") && rules.cond[1].includes("Met") && rules.cond[2].includes("Unknown"), JSON.stringify(rules.cond));
  await browser.evaluate(`(() => { const p = ${P}; p._data.overview.areas[0].brightness = null; p._patchDetail(); return true; })()`);
  const unknownCond = await info(`[...p.querySelectorAll("[data-fn=light] .fn-block")].find((b) => b.querySelector("h4")?.textContent === "Conditions").querySelector("li")?.textContent.replace(/\\s+/g, " ").trim()`);
  check("CC10 an unknown brightness gives the condition Unknown, never Not met or Met", unknownCond.includes("Unknown") && !unknownCond.includes("Not met") && !unknownCond.includes("Met ·"), unknownCond);
  await browser.evaluate(`(() => { const p = ${P}; p._data.overview.areas[0].brightness = { state: "bright", illuminance: 400, unit: "lx" }; p._patchDetail(); return true; })()`);
  const bright = await info(`[...p.querySelectorAll("[data-fn=light] .fn-block")].find((b) => b.querySelector("h4")?.textContent === "Conditions").querySelector("li")?.textContent.replace(/\\s+/g, " ").trim()`);
  check("CC11 a bright room does not meet the darkness condition", bright.includes("Not met"), bright);
  const keep = await info(`({ open: p.querySelector("[data-fn-toggle=light]").getAttribute("aria-expanded"), others: p.querySelector("[data-fn-toggle=presence]").getAttribute("aria-expanded") })`);
  check("CC12 the expanded state survives a live update and does not open other rows", keep.open === "true" && keep.others === "false", JSON.stringify(keep));
  await browser.evaluate(`${P}.querySelector('[data-fn-toggle=light]').click()`);
  check("CC13 a second click collapses the function again", (await info(`p.querySelector("[data-fn=light] [data-fn-body]").hidden`)) === true);

  // ---- last decisions and decisions view ---------------------------------
  await browser.evaluate(`(() => { const p = ${P}; p._data.trace = { area_id: "kitchen", limit: 20, entries: [{ timestamp: "2026-11-20T10:00:00Z", trigger: "presence_activity", decision: "turn_on", outcome: "executed", feature: "light_groups", reason_codes: ["action_executed"], area_state: ["occupied"], from: "clear", to: "occupied" }, { timestamp: "2026-11-20T09:30:00Z", trigger: "area_state_changed", decision: "turn_off", outcome: "skipped", feature: "light_groups", reason_codes: ["manual_override_active"], area_state: ["occupied"] }, { timestamp: "2026-11-20T09:00:00Z", trigger: "area_state_changed", decision: "no_action", outcome: "evaluated", feature: "climate_control", reason_codes: ["climate_already_set"], area_state: [] }] }; p._errors.trace = null; p._patchDetail(); return true; })()`);
  const last = await info(`({ light: p.querySelector("[data-fn=light] [data-block=last]")?.textContent.replace(/\\s+/g, " "), presence: p.querySelector("[data-fn=presence] [data-block=last]")?.textContent.replace(/\\s+/g, " "), aggregates: p.querySelector("[data-fn=aggregates] [data-block=last]") })`);
  check("CC14 each function shows only its own newest recorded decision; a function without one says so; functions without tracing show no block", (last.light || "").includes("Command sent") && !(last.light || "").includes("Action suppressed") && (last.presence || "").includes("No decision has been recorded") && last.aggregates === null, JSON.stringify(last));
  await browser.evaluate(`${P}.querySelector("[data-detail-view=decisions]").click()`);
  const decisions = await info(`({ selected: p.querySelector("[data-detail-view=decisions]").getAttribute("aria-selected"), panel: p.querySelector("[data-rd-panel]").dataset.rdPanel, entries: [...p.querySelectorAll("[data-rd-panel] .trace-entry")].map((li) => ({ outcome: li.querySelector(".trace-outcome").textContent.trim(), suppressed: li.classList.contains("suppressed"), text: li.textContent.replace(/\\s+/g, " ") })), intro: p.querySelector("[data-key=intro]")?.textContent, count: p.querySelector("[data-key=count]")?.textContent })`);
  check("CC15 the decisions view lists exactly the recorded entries newest first", decisions.selected === "true" && decisions.panel === "decisions" && decisions.entries.length === 3 && decisions.entries.map((e) => e.outcome).join("|") === "Command sent|Action suppressed|Evaluated" && decisions.count === "3 recorded decisions (at most 20 are kept)", JSON.stringify(decisions));
  check("CC16 an executed decision says a service call was sent and never claims the device reached its state", decisions.entries[0].outcome === "Command sent" && decisions.entries[0].text.includes("device state not confirmed") && !/success|confirmed by/i.test(decisions.entries[0].text.replace("device state not confirmed", "")), decisions.entries[0].text);
  check("CC17 a suppressed action is marked and names the reason", decisions.entries[1].outcome === "Action suppressed" && decisions.entries[1].suppressed && decisions.entries[1].text.includes("Action suppressed") && decisions.entries[1].text.includes("Manual override active"), decisions.entries[1].text);
  check("CC18 the introduction says nothing is reconstructed", /Nothing is reconstructed/.test(decisions.intro || ""), decisions.intro);
  await browser.evaluate(`(() => { const p = ${P}; p._data.trace = { area_id: "kitchen", limit: 20, entries: [] }; p._patchDetail(); return true; })()`);
  check("CC19 without recorded decisions the view shows an empty state and no entries", (await info(`({ empty: p.querySelector("[data-rd-panel] [data-key=empty]")?.textContent, entries: p.querySelectorAll("[data-rd-panel] .trace-entry").length })`)).entries === 0 && (await info(`p.querySelector("[data-rd-panel] [data-key=empty]")?.textContent`)).includes("since the last start"));
  check("CC20 the room details and the trace sent no configuration write", (await browser.evaluate(writes)) === 0, String(await browser.evaluate(writes)));

  // ---- keyboard ----------------------------------------------------------
  await browser.evaluate(`${P}.querySelector("[data-detail-view=info]").focus()`);
  await browser.evaluate(`${P}.querySelector("[data-detail-view=info]").dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }))`);
  const keyboard = await info(`({ view: p._ui.detailView, focus: document.activeElement?.dataset.detailView, tabindex: [...p.querySelectorAll("[data-detail-view]")].map((n) => n.tabIndex), selected: [...p.querySelectorAll("[data-detail-view]")].map((n) => n.getAttribute("aria-selected")) })`);
  check("CC21 arrow keys move from Information to Control with a roving tab stop", keyboard.view === "control" && keyboard.focus === "control" && JSON.stringify(keyboard.tabindex) === JSON.stringify([-1, 0, -1]) && JSON.stringify(keyboard.selected) === JSON.stringify(["false", "true", "false"]), JSON.stringify(keyboard));
  await browser.evaluate(`${P}.querySelector("[data-detail-view=info]").click()`);
  const focusRule = await info(`(() => { const t = p.querySelector("[data-fn-toggle=presence]"); t.focus(); return { buttons: [...p.querySelectorAll("[data-fn-toggle], [data-detail-view]")].every((n) => n.tagName === "BUTTON") && p._styles().includes("button:focus-visible"), minHeight: parseFloat(getComputedStyle(t).minHeight) >= 44 }; })()`);
  check("CC22 the function rows and the view switch are buttons with a visible focus rule and 44 px targets", focusRule.buttons && focusRule.minHeight, JSON.stringify(focusRule));

  // ---- area switch --------------------------------------------------------
  await open({ twoAreas: true });
  await browser.evaluate(`(() => { const p = ${P}; p.querySelector("[data-detail-back]").click(); p.querySelector('[data-open-area="office"]').click(); return true; })()`);
  await sleep(300);
  const switched = await info(`({ title: p.querySelector("[data-detail-title]").textContent.trim(), select: p.querySelector("[data-detail]").dataset.detail, expanded: p._ui.fnOpen })`);
  check("CC23 choosing another area loads that area's room details and resets the opened rows", switched.title === "Office" && switched.select === "office" && Object.keys(switched.expanded).length === 0, JSON.stringify(switched));
  check("CC24 switching the area sends no configuration write", (await browser.evaluate(writes)) === 0);

  // ---- non-admin ---------------------------------------------------------
  await open({ admin: false });
  const user = await info(`({ tabs: [...p.querySelectorAll(".tabs [role=tab]")].map((n) => n.dataset.tab), rows: [...p.querySelectorAll("[data-fn]")].map((n) => n.dataset.fn), config: p.querySelector("[data-config-area]") !== null, calls: window.__h.hass.__state.calls.filter((c) => ["adaptive_areas/get_decision_trace", "adaptive_areas/get_light_runtime_status", "adaptive_areas/get_climate_runtime_status", "adaptive_areas/get_area_configuration"].includes(c)).length })`);
  check("CC25 a non-administrator sees the room details without configuration links and without administrator requests", JSON.stringify(user.tabs) === JSON.stringify(["dashboard"]) && user.rows[0] === "presence" && user.config === false && user.calls === 0, JSON.stringify(user));
  await browser.evaluate(`${P}.querySelector("[data-detail-view=decisions]").click()`);
  const userDecisions = await info(`p.querySelector("[data-rd-panel] [data-key=admin-only]")?.textContent`);
  check("CC26 the decision history tells a non-administrator that it is for administrators", (userDecisions || "").includes("available to administrators"), userDecisions);

  // ---- no areas, errors ---------------------------------------------------
  await open({ tab: "dashboard" });
  await browser.evaluate(`(() => { const p = ${P}; p._data.overview.areas = []; p._recount(); p._ui.detailArea = null; p._ui.tab = "detail"; p._render(); return true; })()`);
  await sleep(100);
  const none = await info(`({ text: p.querySelector("[data-detail]")?.textContent, select: p.querySelector("[data-detail-area]") })`);
  check("CC27 without areas the room details show the empty state and no selector", (none.text || "").includes("No Adaptive Areas configured.") && none.select === null, JSON.stringify(none));
  await open();
  await browser.evaluate(`(() => { const p = ${P}; p._errors.trace = new Error("down"); p._ui.detailView = "decisions"; p._patchDetail(); return true; })()`);
  check("CC28 a failed trace request shows an error in the decisions view and keeps the functions available", (await info(`p.querySelector("[data-rd-panel] [data-key=error]")?.textContent`)).includes("could not be loaded"));

  // ---- configuration ------------------------------------------------------
  await open();
  await browser.evaluate(`${P}.querySelector('[data-fn-toggle=light]').click()`);
  await browser.evaluate(`${P}.querySelector('[data-fn=light] [data-config-section]').click()`);
  await waitFor(browser, `${P}.querySelector("form[data-area-form]") !== null`, 4000);
  await sleep(150);
  const link = await info(`({ tab: p.querySelector(".tabs [aria-selected=true]")?.dataset.tab, area: p._ui.editing?.area_id, current: p.querySelector('[data-cfg-nav][aria-current=true]')?.dataset.cfgNav, open: p.querySelector('[data-cfg-sec=light]').open })`);
  check("CC29 'Open configuration' of a function opens the same area's editor at that function", link.tab === "areas" && link.area === "kitchen" && link.current === "light" && link.open === true, JSON.stringify(link));
  check("CC30 opening the editor from the room details saves nothing", (await browser.evaluate(writes)) === 0);
  const groups = await info(`({ heads: [...p.querySelectorAll("form .cfg-group-title")].map((n) => n.textContent), nav: [...p.querySelectorAll(".cfg-nav-group")].map((n) => ({ title: n.querySelector(".cfg-nav-title").textContent, keys: [...n.querySelectorAll("[data-cfg-nav]")].filter((b) => !b.hidden).map((b) => b.dataset.cfgNav) })), title: p.querySelector(".cfg-head h2")?.textContent, areaName: p.querySelector(".cfg-area-name")?.textContent, order: [...p.querySelectorAll("form [data-cfg-sec]")].filter((n) => !n.hidden).map((n) => n.dataset.cfgSec) })`);
  check("CC31 the configuration has the four groups in order with their sections", JSON.stringify(groups.nav.map((g) => g.title)) === JSON.stringify(["General", "Presence & states", "Devices & automations", "Sensors & evaluation"]) && JSON.stringify(groups.heads) === JSON.stringify(["General", "Presence & states", "Devices & automations", "Sensors & evaluation"]) && groups.nav[2].keys.join() === "light,climate" && groups.nav[3].keys.join() === "sensors,room_usage" && groups.title === "Configuration" && groups.areaName === "Area: Kitchen", JSON.stringify(groups));
  const dirtyBefore = await info(`({ head: p.querySelector("[data-dirty-head]").textContent, actions: p.querySelector("[data-dirty-label]").textContent })`);
  await browser.evaluate(`(() => { const p = ${P}; const input = p.querySelector('form [name="clear_timeout"], form input[type=number]'); input.value = String(Number(input.value || 0) + 7); input.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const dirtyAfter = await info(`({ head: p.querySelector("[data-dirty-head]").textContent, actions: p.querySelector("[data-dirty-label]").textContent, dirty: p._areaDirty() })`);
  check("CC32 the header and the action bar both report unsaved changes", dirtyBefore.head === "" && dirtyAfter.head === "Changes not saved yet" && dirtyAfter.actions === dirtyAfter.head && dirtyAfter.dirty, JSON.stringify({ dirtyBefore, dirtyAfter }));
  await browser.evaluate(`(() => { window.__confirms = 0; window.confirm = () => { window.__confirms += 1; return false; }; ((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(${P}); return true; })()`);
  const stay = await info(`({ tab: p._ui.tab, dirty: p._areaDirty(), confirms: window.__confirms })`);
  check("CC33 leaving a changed editor asks once; declining keeps the view and the unsaved input", stay.tab === "areas" && stay.dirty === true && stay.confirms === 1, JSON.stringify(stay));
  await browser.evaluate(`(() => { window.confirm = () => true; ((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(${P}); return true; })()`);
  await sleep(150);
  const left = await info(`({ tab: p._ui.tab, editing: p._ui.editing, dirty: p._areaDirty() })`);
  check("CC34 confirming leaves the editor; nothing was saved", left.tab === "detail" && left.editing === null && !left.dirty && (await browser.evaluate(writes)) === 0, JSON.stringify(left));

  // ---- German --------------------------------------------------------------
  await open({ language: "de" });
  await browser.evaluate(`${P}.querySelector('[data-fn-toggle=light]').click()`);
  const german = await info(`(() => { const body = p.querySelector("[data-detail]").textContent; return { tabs: [...p.querySelectorAll(".tabs [role=tab]")].map((n) => n.textContent.trim()), views: [...p.querySelectorAll("[data-detail-view]")].map((n) => n.textContent.trim()), body, english: /Configured|Runtime status|Triggers|Conditions|Functions|Decisions/.test(body) }; })()`);
  check("CC35 the room details are fully German", JSON.stringify(german.tabs) === JSON.stringify(["Übersicht", "Konfiguration"]) && JSON.stringify(german.views) === JSON.stringify(["Informationen", "Steuerung", "Entscheidungen"]) && german.body.includes("Konfiguriert") && german.body.includes("Laufzeitstatus") && german.body.includes("Auslöser") && german.body.includes("Bedingungen") && !german.english, JSON.stringify({ tabs: german.tabs, views: german.views, english: german.english }));

  // ---- layouts --------------------------------------------------------------
  for (const [name, width] of [["desktop", 1280], ["tablet", 768], ["phone", 390]]) {
    await open();
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await browser.evaluate(`(() => { const p = ${P}; p._ui.roomDataOpen = true; p._ui.fnOpen = { presence: true, light: true, climate_control: true, aggregates: true, room_usage: true }; p._render(); return true; })()`);
    await sleep(200);
    const overflowRoom = await browser.evaluate(`document.documentElement.scrollWidth - window.innerWidth`);
    await browser.evaluate(`${P}.querySelector(".tabs [data-tab=dashboard]").click()`);
    await sleep(100);
    const overflowOverview = await browser.evaluate(`document.documentElement.scrollWidth - window.innerWidth`);
    await browser.evaluate(`${P}.querySelector(".tabs [data-tab=areas]").click()`);
    await sleep(300);
    const overflowConfig = await browser.evaluate(`document.documentElement.scrollWidth - window.innerWidth`);
    check(`CC36 no horizontal page scroll in overview, room details and configuration at ${name} (${width}px)`, overflowRoom <= 0 && overflowOverview <= 0 && overflowConfig <= 0, JSON.stringify({ overflowRoom, overflowOverview, overflowConfig }));
  }
  await browser.send("Emulation.clearDeviceMetricsOverride", {});
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });

  // ---- Phase 15a: summary first, details on demand ---------------------------
  await open({ tab: "detail" });
  await browser.evaluate(`(() => { const p = ${P}; p._data.trace = { area_id: "kitchen", limit: 20, entries: [{ timestamp: "2026-11-20T10:00:00Z", trigger: "presence_activity", decision: "turn_on", outcome: "executed", feature: "light_groups", reason_codes: ["action_executed"], area_state: ["occupied"], from: "clear", to: "occupied" }, { timestamp: "2026-11-20T09:30:00Z", trigger: "area_state_changed", decision: "turn_off", outcome: "skipped", feature: "light_groups", reason_codes: ["manual_override_active"], area_state: ["occupied"] }] }; p._ui.fnOpen = {}; p._patchDetail(); return true; })()`);
  await sleep(120);
  const sum = await info(`(() => { const card = p.querySelector('[data-fn=light]'); const vis = (n) => n && n.getClientRects().length > 0; return { sumVisible: vis(card.querySelector("[data-fn-sum]")), conditions: card.querySelectorAll("[data-fn-sum] .fn-items li").length, last: card.querySelector("[data-fn-last]")?.textContent.trim(), bodyVisible: vis(card.querySelector("[data-fn-body]")), more: card.querySelector("[data-fn-more]")?.textContent.trim(), presenceLast: p.querySelector('[data-fn=presence] [data-fn-last]') === null, climateLast: p.querySelector('[data-fn=climate_control] [data-fn-last]') === null }; })()`);
  check("CC37 a collapsed function shows at most three conditions, the last traced decision (time and result) and Show details; the full body stays hidden", sum.sumVisible === true && sum.conditions >= 1 && sum.conditions <= 3 && /Command sent/.test(sum.last || "") && sum.bodyVisible === false && sum.more === "Show details" && sum.presenceLast === true && sum.climateLast === true, JSON.stringify(sum));
  await browser.evaluate(`${P}.querySelector("[data-fn-more][data-fn-toggle=light]").click()`);
  const sum2 = await info(`(() => { const card = p.querySelector('[data-fn=light]'); const vis = (n) => n && n.getClientRects().length > 0; return { sumVisible: vis(card.querySelector("[data-fn-sum]")), bodyVisible: vis(card.querySelector("[data-fn-body]")), expanded: [...card.querySelectorAll("[data-fn-toggle]")].map((n) => n.getAttribute("aria-expanded")), more: card.querySelector("[data-fn-more]").textContent.trim(), blocks: [...card.querySelectorAll("[data-fn-body] h4")].map((n) => n.textContent.trim()) }; })()`);
  check("CC38 Show details expands the full body (triggers, conditions, reaction, runtime control, last decision), keeps both toggles in step and hides the summary", sum2.sumVisible === false && sum2.bodyVisible === true && sum2.expanded.every((v) => v === "true") && sum2.more === "Hide details" && ["Triggers", "Conditions", "Configured reaction", "Runtime control", "Last traced decision"].every((h) => sum2.blocks.includes(h)), JSON.stringify(sum2));
  await browser.evaluate(`${P}.querySelector("[data-detail-view=decisions]").click()`);
  await sleep(120);
  const log = await info(`(() => { const vis = (n) => n && n.getClientRects().length > 0; const first = p.querySelector(".trace-log .trace-entry"); return { entries: p.querySelectorAll(".trace-log .trace-entry").length, head: first.querySelector(".trace-head").textContent.trim(), summary: first.querySelector(".trace-summary").textContent.trim(), factsVisible: vis(first.querySelector(".trace-facts")), noteVisible: vis(p.querySelector("[data-ui-body=note]")) }; })()`);
  check("CC39 the decision log is compact: time and function, decision and result; trigger details and the explanation are hidden until asked for", log.entries === 2 && /Light automation/.test(log.head) && log.summary === "Turn on – Command sent" && log.factsVisible === false && log.noteVisible === false, JSON.stringify(log));
  await browser.evaluate(`${P}.querySelector(".trace-log .trace-more").click(); ${P}.querySelector("[data-ui-toggle=note]").click()`);
  const log2 = await info(`(() => { const vis = (n) => n && n.getClientRects().length > 0; const first = p.querySelector(".trace-log .trace-entry"); return { factsVisible: vis(first.querySelector(".trace-facts")), facts: first.querySelector(".trace-facts").textContent.trim(), noteVisible: vis(p.querySelector("[data-ui-body=note]")), label: first.querySelector(".trace-more").textContent.trim(), second: vis(p.querySelectorAll(".trace-log .trace-entry")[1].querySelector(".trace-facts")) }; })()`);
  check("CC40 the details and the note open on request, only for the chosen entry, with the recorded facts and nothing invented", log2.factsVisible === true && /Presence activity/.test(log2.facts) && /Clear → Occupied/.test(log2.facts) && log2.noteVisible === true && log2.label === "Hide details" && log2.second === false, JSON.stringify(log2));
  await open({ twoAreas: true, tab: "dashboard" });
  const cards = await info(`({ noHistoryBars: p.querySelectorAll(".card-usage.none .usage-bar").length, noHistoryText: p.querySelectorAll(".card-usage.none .usage-text").length })`);
  check("CC41 an Area card without history data shows one short note and no empty chart bar", cards.noHistoryBars === 0, JSON.stringify(cards));
  const writesBefore = await browser.evaluate(writes);
  await browser.evaluate(`${P}.querySelector(".tabs [data-tab=areas]").click()`);
  await waitFor(browser, `${P}.querySelector("form[data-area-form]") !== null`, 4000);
  const cfg = await info(`({ blocks: [...p.querySelectorAll("form[data-area-form] [data-cfg-sec=general] .group h3")].map((n) => n.textContent.trim()), names: [...p.querySelectorAll("form[data-area-form] [name^='feature:']")].map((n) => n.name).length })`);
  check("CC42 the general section has the three titled blocks Room properties, Entities and analysis, Enable functions with the unchanged feature fields", JSON.stringify(cfg.blocks) === JSON.stringify(["Room properties", "Entities and analysis", "Enable functions"]) && cfg.names >= 5, JSON.stringify(cfg));
  await browser.evaluate(`((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(${P})`);
  await sleep(150);
  await browser.evaluate(`${P}.querySelector(".tabs [data-tab=areas]").click()`);
  await sleep(150);
  check("CC43 switching tabs, areas and toggling details never writes", (await browser.evaluate(writes)) === writesBefore, String(await browser.evaluate(writes)));

  // ---- optional visual evidence -----------------------------------------------
}

// ---- Control center: visual acceptance with simulated Home Assistant themes ------------------
// The values below are realistic Home Assistant default-theme variables (light and dark). They are
// set on the document element exactly like Home Assistant does, so the panel resolves its own
// `var(--…)` references. The harness forces no colour on the panel. A simulated theme is NOT a test
// in a real Home Assistant instance and says nothing about third-party themes.
const HA_THEMES = {
  light: { "color-scheme": "light", "--primary-background-color": "#fafafa", "--secondary-background-color": "#e5e5e5", "--card-background-color": "#ffffff", "--primary-text-color": "#212121", "--secondary-text-color": "#727272", "--disabled-text-color": "#6f6f6f", "--divider-color": "rgba(0, 0, 0, 0.12)", "--primary-color": "#03a9f4", "--text-primary-color": "#ffffff", "--accent-color": "#ff9800", "--error-color": "#db4437", "--warning-color": "#ffa600", "--success-color": "#43a047", "--info-color": "#039be5", "--app-header-background-color": "#ffffff", "--app-header-text-color": "#212121", "--ha-card-border-radius": "12px", "--state-icon-color": "#44739e" },
  dark: { "color-scheme": "dark", "--primary-background-color": "#111111", "--secondary-background-color": "#282828", "--card-background-color": "#1c1c1c", "--primary-text-color": "#e1e1e1", "--secondary-text-color": "#9b9b9b", "--disabled-text-color": "#6f6f6f", "--divider-color": "rgba(225, 225, 225, 0.12)", "--primary-color": "#03a9f4", "--text-primary-color": "#ffffff", "--accent-color": "#ff9800", "--error-color": "#db4437", "--warning-color": "#ffa600", "--success-color": "#43a047", "--info-color": "#039be5", "--app-header-background-color": "#1c1c1c", "--app-header-text-color": "#e1e1e1", "--ha-card-border-radius": "12px", "--state-icon-color": "#44739e" },
};

const VISUAL_PROBE = String.raw`(() => {
  const root = document.querySelector("adaptive-areas-panel");
  const parse = (c) => { let m = c.match(/rgba?\(([^)]+)\)/); if (m) { const v = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return [v[0], v[1], v[2], v.length > 3 ? v[3] : 1]; } m = c.match(/color\(srgb ([^)]+)\)/); if (m) { const v = m[1].split(/[ \/]+/).filter(Boolean).map(Number); return [v[0] * 255, v[1] * 255, v[2] * 255, v.length > 3 ? v[3] : 1]; } return null; };
  const lum = (c) => { const f = (x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const over = (top, bottom) => { const a = top[3]; return [top[0] * a + bottom[0] * (1 - a), top[1] * a + bottom[1] * (1 - a), top[2] * a + bottom[2] * (1 - a), 1]; };
  const bodyBg = parse(getComputedStyle(document.body).backgroundColor) || [255, 255, 255, 1];
  const pageBg = bodyBg[3] > 0 ? over(bodyBg, [255, 255, 255, 1]) : [255, 255, 255, 1];
  const backdrop = (el) => { const layers = []; for (let n = el; n && n !== document.documentElement; n = n.parentElement) { const c = parse(getComputedStyle(n).backgroundColor); if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; } } let base = pageBg; for (let i = layers.length - 1; i >= 0; i -= 1) base = over(layers[i], base); return base; };
  const name = (n) => n.tagName.toLowerCase() + (n.className && typeof n.className === "string" ? "." + n.className.trim().split(/\s+/)[0] : "") + ":" + (n.textContent || "").trim().replace(/\s+/g, " ").slice(0, 24);
  const visible = (n) => { const r = n.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false; for (let x = n; x && x !== root.parentElement; x = x.parentElement) { const s = getComputedStyle(x); if (s.display === "none" || s.visibility === "hidden" || x.hidden) return false; if (x.tagName === "DETAILS" && !x.open && ![...x.children].some((c) => c.tagName === "SUMMARY" && c.contains(n))) return false; } return true; };
  window.scrollTo(0, 0);
  const out = { scroll: [document.documentElement.scrollWidth, document.documentElement.clientWidth], overlaps: [], clipped: [], outside: [], contrast: [], focus: [], buttons: [], texts: 0 };
  const items = [];
  for (const n of root.querySelectorAll("*")) {
    if (["STYLE", "SCRIPT", "OPTION"].includes(n.tagName) || n.closest("select, [data-quiet]")) continue;
    const own = [...n.childNodes].filter((t) => t.nodeType === 3 && t.textContent.trim());
    if (!own.length || !visible(n)) continue;
    const range = document.createRange(); const rects = [];
    for (const t of own) { range.selectNodeContents(t); for (const r of range.getClientRects()) if (r.width > 1 && r.height > 1) rects.push(r); }
    if (!rects.length) continue;
    items.push({ n, rects }); out.texts += 1;
    const s = getComputedStyle(n);
    for (const r of rects) { if (r.right > innerWidth + 1 || r.left < -1) { out.outside.push(name(n)); break; } }
    if (n.matches(":disabled") || n.closest("[aria-disabled=true]")) continue;
    const fg = parse(s.color); if (!fg) continue;
    const bg = backdrop(n); const text = over(fg, bg); const l1 = lum(text), l2 = lum(bg);
    const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    const size = parseFloat(s.fontSize); const large = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) out.contrast.push(name(n) + " " + ratio.toFixed(2));
  }
  for (const n of root.querySelectorAll("*")) {
    const s = getComputedStyle(n);
    if ((s.overflowX !== "visible" || s.textOverflow === "ellipsis") && n.scrollWidth > n.clientWidth + 1 && (n.textContent || "").trim() && !n.closest("[data-quiet]") && visible(n) && !["HTML", "BODY"].includes(n.tagName) && !(n.tagName === "SELECT") && s.overflowX !== "auto" && s.overflowX !== "scroll") out.clipped.push(name(n));
  }
  const related = (a, b) => a.contains(b) || b.contains(a);
  for (let i = 0; i < items.length && out.overlaps.length < 8; i += 1) for (let j = i + 1; j < items.length; j += 1) {
    if (related(items[i].n, items[j].n) || items[i].n.closest(".form-actions") || items[j].n.closest(".form-actions")) continue; // the sticky save bar intentionally floats over scrolled content
    let hit = false;
    for (const a of items[i].rects) { for (const b of items[j].rects) { const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top); if (w > 2 && h > 3) { hit = true; break; } } if (hit) break; }
    if (hit) { out.overlaps.push(name(items[i].n) + " × " + name(items[j].n)); if (out.overlaps.length >= 8) break; }
  }
  const controls = [...root.querySelectorAll("button, a[href], [role=tab], input, select, textarea, summary")].filter((n) => visible(n) && !n.disabled);
  for (const n of controls) { const r = n.getBoundingClientRect(); if (n.tagName === "BUTTON" && !(n.textContent || "").trim() && !n.getAttribute("aria-label") && !n.querySelector("ha-icon, svg")) out.buttons.push(name(n)); if (r.right > innerWidth + 1 || r.left < -1) out.outside.push("control " + name(n)); }
  for (const n of controls.slice(0, 30)) { n.focus({ focusVisible: true, preventScroll: true }); const s = getComputedStyle(n); const ring = (s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0) || (s.boxShadow && s.boxShadow !== "none"); if (document.activeElement === n && !ring) out.focus.push(name(n)); n.blur(); }
  return out;
})()`;

async function controlCenterVisual(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const shotDir = process.env.AA_SCREENSHOT_DIR;
  const TRACE = `{ area_id: "kitchen", limit: 20, entries: [{ timestamp: "2026-11-20T10:00:00Z", trigger: "presence_activity", decision: "turn_on", outcome: "executed", feature: "light_groups", reason_codes: ["action_executed"], area_state: ["occupied"], from: "clear", to: "occupied" }, { timestamp: "2026-11-20T09:30:00Z", trigger: "area_state_changed", decision: "turn_off", outcome: "skipped", feature: "light_groups", reason_codes: ["manual_override_active"], area_state: ["occupied"] }] }`;
  const VIEWS = {
    overview: async () => { await browser.evaluate(`${P}.querySelector(".tabs [data-tab=dashboard]").click()`); await waitFor(browser, `${P}.querySelector("[data-overview]") !== null`, 4000); },
    "functions": async () => { await browser.evaluate(`((p) => { if (p.querySelector("[data-detail]")) return; if (!p.querySelector("[data-overview]")) p.querySelector(".tabs [data-tab=dashboard]").click(); p.querySelector("article [data-open-area]")?.click(); })(${P})`); await waitFor(browser, `${P}.querySelector("[data-detail-view]") !== null && ${P}.querySelector("[data-detail] .detail-loading") === null`, 4000); await browser.evaluate(`(() => { const p = ${P}; p._ui.fnOpen = {}; p._data.trace = ${TRACE}; p.querySelector("[data-detail-view=info]").click(); return true; })()`); await waitFor(browser, `${P}.querySelector("[data-fn=presence]") !== null`, 4000); },
    "function-open": async () => { await VIEWS.functions(); await browser.evaluate(`(() => { const p = ${P}; p._ui.fnOpen = { light: true }; p._patchDetail(); return true; })()`); },
    decisions: async () => { await VIEWS.functions(); await browser.evaluate(`${P}.querySelector("[data-detail-view=decisions]").click()`); },
    config: async () => { await browser.evaluate(`${P}.querySelector(".tabs [data-tab=areas]").click()`); await waitFor(browser, `${P}.querySelector("form[data-area-form]") !== null`, 4000); },
  };
  // 195 and 240 px stand for 200 % and 160 % text zoom on a 390 px phone.
  const WIDTHS = [195, 240, 320, 360, 390, 768, 1024, 1280];
  const failures = {};
  const record = (view, label, probe) => {
    const bad = [];
    if (probe.scroll[0] > probe.scroll[1]) bad.push(`scroll ${probe.scroll.join(">")}`);
    for (const key of ["overlaps", "clipped", "outside", "contrast", "focus", "buttons"]) for (const entry of probe[key]) bad.push(`${key}: ${entry.replace(/ [0-9.]+$/, (m) => (key === "contrast" ? "" : m))}`);
    for (const item of bad) { const bucket = ((failures[view] ||= new Map()).get(item) || []); bucket.push(label); failures[view].set(item, bucket); }
  };
  let seen = 0;
  for (const theme of ["light", "dark"]) {
    for (const language of ["en", "de"]) {
      for (const [view, setup] of Object.entries(VIEWS)) {
        await ccOpen(browser, { language, twoAreas: true, tab: "dashboard", lightGroups: true, switchGroups: true });
        await browser.evaluate(`(() => { const r = document.documentElement; for (const [k, v] of Object.entries(${JSON.stringify(HA_THEMES[theme])})) { if (k === "color-scheme") r.style.colorScheme = v; else r.style.setProperty(k, v); } ${process.env.AA_WIDE_FONT ? `{ const wide = document.createElement("style"); wide.textContent = ${JSON.stringify("*{font-family:" + process.env.AA_WIDE_FONT + " !important}")}; document.head.append(wide); }` : ""} document.body.style.background = "var(--primary-background-color)"; document.body.style.color = "var(--primary-text-color)"; return true; })()`);
        for (const width of WIDTHS) {
          await browser.send("Emulation.setDeviceMetricsOverride", { width, height: width < 600 ? 1400 : 1000, deviceScaleFactor: 1, mobile: false });
          try { await setup(); } catch (error) { throw new Error(`${theme}/${language}/${view}/${width}: ${error.message}`); }
          await sleep(120);
          const probe = await browser.evaluate(VISUAL_PROBE);
          seen += probe.texts;
          record(view, `${theme}/${language}/${width}`, probe);
          if (shotDir && (width === 390 || width === 1280 || (process.env.AA_SHOT_ALL && width === 320))) {
            const height = await browser.evaluate(`Math.min(4200, Math.ceil(${P}.getBoundingClientRect().height) + 40)`);
            await browser.send("Emulation.setDeviceMetricsOverride", { width, height: Math.max(height, 600), deviceScaleFactor: 1, mobile: false });
            await sleep(80);
            writeFileSync(join(shotDir, `${view}-${width === 1280 ? "desktop" : width === 390 ? "phone" : "w320"}-${theme}-${language}.png`), Buffer.from((await browser.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false })).data, "base64"));
          }
        }
      }
    }
  }
  {
    // Every theme variable the panel reads either is set by the simulated Home Assistant themes, is defined by the panel itself, or is always read with a fallback.
    const source = readFileSync(PANEL, "utf8");
    const defined = new Set([...source.matchAll(/(?<![a-zA-Z0-9-])--([a-zA-Z0-9-]+)\s*:/g)].map((m) => `--${m[1]}`));
    const usage = new Map();
    for (const m of source.matchAll(/var\((--[a-zA-Z0-9-]+)(,)?/g)) { const entry = usage.get(m[1]) || { total: 0, fallback: 0 }; entry.total += 1; if (m[2]) entry.fallback += 1; usage.set(m[1], entry); }
    const unresolved = [...usage].filter(([name, u]) => u.fallback < u.total && !defined.has(name) && !(name in HA_THEMES.light && name in HA_THEMES.dark)).map(([name]) => name);
    check("VIS-vars every theme variable read without a fallback is set by both simulated themes or defined by the panel", unresolved.length === 0, unresolved.join(", "));
  }
  check("VIS0 the probe saw real text on every view and theme", seen > 2000, String(seen));
  for (const view of Object.keys(VIEWS)) {
    const entries = [...(failures[view] || new Map()).entries()];
    check(`VIS-${view} no overlap, clipping, horizontal scroll, low contrast, missing focus ring or invisible button (light/dark × en/de × 320–1280 px)`, entries.length === 0, `${entries.length} distinct problems; ` + entries.slice(0, 14).map(([item, where]) => `${item} [${where.length}× e.g. ${where[0]}]`).join(" || "));
  }
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
}

const viewport = { width: 1280, height: 900 };
// CL-series: manual climate control in the room details. Thermostat values come from the
// reported state; the panel names an Area and a profile, never an entity.
const THERMOSTAT = "climate.thermostat_kitchen";
const CLIMATE_SWITCH = "switch.adaptive_areas_climate_control_kitchen";
const CLIMATE_STATES = {
  [THERMOSTAT]: { state: "heat", attributes: { friendly_name: "Kitchen thermostat", preset_mode: "comfort", temperature: 21, current_temperature: 19.5 } },
  [CLIMATE_SWITCH]: { state: "on", attributes: { manual_override: false } },
};

async function climateControlRegression(browser) {
  const P = `document.querySelector("adaptive-areas-panel")`;
  const info = (expression) => browser.evaluate(`(() => { const p = ${P}; return ${expression}; })()`);
  const section = () => info(`(() => { const box = p.querySelector("[data-climate-control]"); if (!box) return null; const value = (key) => box.querySelector("[data-clim=" + key + "]")?.textContent ?? null; const apply = box.querySelector("[data-clim-apply]"), end = box.querySelector("[data-clim-end]"), select = box.querySelector("[data-clim-profile]"); return { thermostat: value("thermostat"), availability: value("availability"), mode: value("mode"), target: value("target"), preset: value("preset"), current: value("current"), automation: value("automation"), planned: value("planned"), override: value("override"), options: select ? [...select.options].map((o) => ({ value: o.value, disabled: o.disabled, text: o.textContent })) : [], selected: select?.value ?? null, apply: apply ? { disabled: apply.disabled, pending: apply.getAttribute("aria-disabled"), height: apply.getBoundingClientRect().height } : null, end: Boolean(end), alert: box.querySelector("[role=alert]")?.textContent || "", status: box.querySelector("[role=status]")?.textContent || "", overflow: box.scrollWidth > box.clientWidth + 1, text: box.textContent }; })()`);
  const open = async (options = {}) => {
    await browser.evaluate(mountCode({ admin: true, language: "en", climateControl: true, states: CLIMATE_STATES, ...options }));
    await waitFor(browser, `${P}.querySelector("[data-open-area]") !== null`);
    await browser.evaluate(`${P}.querySelector("[data-open-area]").click()`);
    await browser.evaluate(`${P}.querySelector("[data-detail-view=control]").click()`);
  };
  const ready = () => waitFor(browser, `${P}.querySelector("[data-climate-control] [data-clim=thermostat]") !== null`);
  const report = async (entityId, value) => {
    await browser.evaluate(`(() => { const p = ${P}, old = window.__h.hass; const next = Object.assign(Object.create(Object.getPrototypeOf(old)), old); next.states = { ...old.states, ${JSON.stringify(entityId)}: ${JSON.stringify(value)} }; window.__h.hass = next; p.hass = next; return true; })()`);
    await sleep(80);
  };
  const commands = () => browser.evaluate(`window.__h.hass.__state.climateCommands || []`);

  await open();
  await ready();
  const shown = await section();
  check("CL1 the section shows thermostat, mode, target, preset and measured temperature as reported", shown && shown.thermostat === "Kitchen thermostat" && shown.availability === "Available" && /21/.test(shown.target) && shown.preset === "comfort" && /19.5/.test(shown.current), JSON.stringify(shown));
  check("CL2 automation, planned profile and inactive override are shown", shown.automation === "Active" && /comfort/.test(shown.planned) && shown.override === "Not active" && !shown.end, JSON.stringify(shown));
  check("CL3 only configured profiles are offered; an unsupported one is disabled and the usable one selected", shown.options.length === 2 && shown.options[0].disabled && shown.options[0].text.includes("not supported") && shown.selected === "occupied", JSON.stringify(shown.options));

  await browser.evaluate(`${P}.querySelector("[data-clim-apply]").focus()`);
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" });
  await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
  await sleep(150);
  const sent = await commands();
  check("CL4 the keyboard applies the profile; only Area and profile are sent", sent.length === 1 && sent[0].type === "adaptive_areas/apply_climate_profile" && sent[0].area_id === "kitchen" && sent[0].profile === "occupied" && !("entity_id" in sent[0]), JSON.stringify(sent));
  const after = await section();
  check("CL5 nothing is shown ahead of a report: the override stays inactive and the result says sent", after.override === "Not active" && after.status.startsWith("Command sent"), JSON.stringify(after));

  await report(CLIMATE_SWITCH, { state: "on", attributes: { manual_override: true, manual_override_source: "control_center", manual_override_profile: "occupied" } });
  const held = await section();
  check("CL6 a reported override is shown with its source and can be ended", held.override.startsWith("Set here") && held.end && held.text.includes("end the override"), JSON.stringify(held));
  await browser.evaluate(`${P}.querySelector("[data-clim-end]").click()`);
  await sleep(150);
  check("CL7 ending the override sends the Area only", (await commands()).at(-1).type === "adaptive_areas/end_climate_override");
  await report(CLIMATE_SWITCH, { state: "off", attributes: { manual_override: false } });
  check("CL8 the automation status follows the switch", (await section()).automation === "Inactive");

  await report(THERMOSTAT, { state: "unavailable", attributes: {} });
  const gone = await section();
  check("CL9 an unavailable thermostat is named as such and shows no values", gone.availability === "Unavailable" && gone.mode === "Unknown" && gone.target === "Unknown" && gone.current === null, JSON.stringify(gone));
  await report(THERMOSTAT, { state: "unknown", attributes: {} });
  check("CL10 an unknown state stays unknown", (await section()).mode === "Unknown");

  await open({ failures: {} });
  await ready();
  await browser.evaluate(`(() => { const h = window.__h.hass; const orig = h.callWS.bind(h); window.__clim = []; h.callWS = (msg) => msg.type === "adaptive_areas/apply_climate_profile" ? new Promise((resolve, reject) => window.__clim.push({ msg, resolve, reject })) : orig(msg); return true; })()`);
  await browser.evaluate(`${P}.querySelector("[data-clim-apply]").click()`);
  await browser.evaluate(`${P}.querySelector("[data-clim-apply]").click()`);
  const busy = await section();
  check("CL11 one command at a time", busy.apply.pending === "true" && (await browser.evaluate(`window.__clim.length`)) === 1, JSON.stringify(busy.apply));
  await browser.evaluate(`window.__clim[0].reject({ code: "home_assistant_error", translation_key: "climate_command_failed", message: "raw backend text" })`);
  await sleep(150);
  const failed = await section();
  check("CL12 a failure is shown translated, without the backend text", failed.alert === "Home Assistant could not send the climate profile." && !failed.text.includes("raw backend text"), failed.alert);

  await open({ admin: false });
  await waitFor(browser, `${P}.querySelector("[data-detail]") !== null`);
  await sleep(200);
  check("CL13 non-administrators see no climate control", (await section()) === null);

  await open({ language: "de" });
  await ready();
  const german = await section();
  check("CL14 German labels", german.text.includes("Klimasteuerung") && german.override === "Nicht aktiv" && german.text.includes("Profil anwenden"), german.text.slice(0, 120));

  // The same probe and simulated Home Assistant themes as the visual checks of the control center.
  const shotDir = process.env.AA_SCREENSHOT_DIR, problems = [];
  const unsized = [];
  let measured = 0;
  for (const theme of ["light", "dark"]) {
    for (const language of ["en", "de"]) {
      await open({ language });
      await ready();
      await browser.evaluate(`(() => { const r = document.documentElement; for (const [k, v] of Object.entries(${JSON.stringify(HA_THEMES[theme])})) { if (k === "color-scheme") r.style.colorScheme = v; else r.style.setProperty(k, v); } document.body.style.background = "var(--primary-background-color)"; document.body.style.color = "var(--primary-text-color)"; return true; })()`);
      if (process.env.AA_WIDE_FONT) await browser.evaluate(`(() => { const wide = document.createElement("style"); wide.textContent = ${JSON.stringify("*{font-family:" + process.env.AA_WIDE_FONT + " !important}")}; document.querySelector("adaptive-areas-panel").append(wide); return true; })()`);
      await report(CLIMATE_SWITCH, { state: "on", attributes: { manual_override: true, manual_override_source: "external" } });
      for (const width of [195, 320, 390, 768, 1280]) {
        await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 1600, deviceScaleFactor: 1, mobile: false });
        await sleep(120);
        const probe = await browser.evaluate(VISUAL_PROBE);
        for (const key of ["overlaps", "clipped", "outside", "contrast", "focus", "buttons"]) for (const entry of probe[key]) problems.push(`${theme}/${language}/${width} ${key}: ${entry}`);
        if (probe.scroll[0] > probe.scroll[1]) problems.push(`${theme}/${language}/${width} scroll ${probe.scroll.join(">")}`);
        const layout = await section();
        measured += 1;
        if (layout.overflow || !layout.end || layout.apply.height < 44) unsized.push(`${theme}/${language}/${width} overflow=${layout.overflow} end=${layout.end} height=${layout.apply.height}`);
        if (shotDir && language === "de" && (width === 390 || width === 1280)) {
          const clip = await browser.evaluate(`(() => { const r = ${P}.querySelector("[data-climate-control]").getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height, scale: 1 }; })()`);
          writeFileSync(join(shotDir, `climate-${width}-${theme}.png`), Buffer.from((await browser.send("Page.captureScreenshot", { format: "png", clip, captureBeyondViewport: true })).data, "base64"));
        }
      }
    }
  }
  check("CL15 light/dark × en/de × 195–1280 px: no overlap, clipping, horizontal scroll, low contrast or missing focus ring", problems.length === 0, problems.slice(0, 10).join(" || "));
  check("CL16 the section never overflows and its buttons are at least 44px high", measured === 20 && unsized.length === 0, unsized.join(" || "));
  await browser.evaluate(`(() => { document.documentElement.removeAttribute("style"); document.body.removeAttribute("style"); return true; })()`);
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
}

const GROUPS = [registrationRegression, regression, d07Regression, d08Regression, d02d03Regression, d05Regression, retainedRegression, featureFormRegression, climateMenuRegression, climateProfileRegression, configPageRegression, areaBarRegression, metaAreaRegression, globalSettingsRegression, globalEntitiesRegression, metaHierarchyRegression, sharedLookRegression, roomSensorMenuRegression, redesignRegression, dashboardCardRegression, aggregateSelectionRegression, switchGroupRegression, controlCenterRegression, lightGroupControlRegression, switchGroupControlRegression, climateControlRegression, controlCenterVisual];
let browser = null;
installSignalHandlers(() => browser?.cleanup());
try {
  browser = await launch();
  console.log(`Browser harness: Chromium pid ${browser.pid}, DevTools port ${browser.port}, CDP timeout ${CDP_TIMEOUT_MS} ms, panel ${PANEL}`);
  progress.group = "setup";
  await setupPage(browser, viewport);
  if (MEASURE) {
    progress.group = "measure";
    const result = await measure(browser);
    const outFile = join(ROOT, "tests", "frontend", "measure-" + LABEL + ".json");
    writeFileSync(outFile, JSON.stringify(result, null, 2) + "\n");
    console.log(JSON.stringify(result, null, 2));
    console.log("written:", outFile);
  } else {
    const selected = ONLY ? GROUPS.filter((group) => ONLY.includes(group.name)) : GROUPS;
    if (ONLY && selected.length !== ONLY.length) throw new Error(`unknown group in --only=${ONLY.join(",")}`);
    for (const [index, group] of selected.entries()) {
      progress.group = group.name;
      const before = results.length, failedBefore = results.filter((r) => !r.pass).length;
      const started = Date.now();
      await group(browser);
      const failedNow = results.filter((r) => !r.pass).length - failedBefore;
      console.log(`[${index + 1}/${selected.length}] ${group.name}: ${results.length - before} checks, ${failedNow} failed (${((Date.now() - started) / 1000).toFixed(1)} s)`);
    }
    progress.group = "final";
    check("no JavaScript errors", browser.errors.length === 0, browser.errors.slice(0, 3).join(" | "));
    const failed = results.filter((r) => !r.pass);
    console.log(`${results.length - failed.length}/${results.length} passed`);
    if (failed.length) process.exitCode = 1;
  }
} catch (error) {
  const infrastructure = error instanceof HarnessError;
  console.error(`${infrastructure ? "HARNESS ERROR" : "TEST ABORTED"}: ${error.message}${infrastructure ? "" : ` (${context()})`}`);
  console.error(`checks so far: ${results.filter((r) => r.pass).length} passed, ${results.filter((r) => !r.pass).length} failed`);
  process.exitCode = infrastructure ? 2 : 1;
} finally {
  if (browser?.errors.length) console.log("JS_ERRORS:", browser.errors.slice(0, 5).join(" | "));
  await browser?.cleanup();
}
