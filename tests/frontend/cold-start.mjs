// Cold start regression checks for the Adaptive Areas panel (test-only, no npm dependencies).
//
// Usage:
//   node tests/frontend/cold-start.mjs                     # regression checks
//   node tests/frontend/cold-start.mjs --verbose           # also print every passing check
//   node tests/frontend/cold-start.mjs --frontend=<dir>    # test another copy of the frontend folder
//   --cdp-timeout=<ms>  time limit per CDP command (default 30000)
//
// The main runner (run.mjs) injects the panel file into the page directly. That skips the
// path Home Assistant uses: the real adaptive-areas-loader.js is loaded as a module script,
// the script's load event fires before the loader's top-level awaits have imported and
// defined the panel, and Home Assistant then creates the element and assigns hass before
// the element is defined. This runner serves the real frontend folder over HTTP and
// reproduces that order in tests/frontend/harness/cold-start.html.
//
// Every scenario is a new browser document, so the module map starts empty. The first
// document runs with a new browser profile, the second with the HTTP cache of the first.
//
// Exit codes: 0 all checks passed; 1 checks failed or a test step aborted; 2 harness
// infrastructure error (see cdp.mjs); 130 SIGINT; 143 SIGTERM.

import { createServer } from "node:http";
import { readFileSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { HarnessError, installSignalHandlers, launchChrome } from "./cdp.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const HARNESS = join(ROOT, "tests", "frontend", "harness");
const FIXTURES = join(ROOT, "tests", "frontend", "fixtures");
const FRONTEND_ARG = process.argv.find((a) => a.startsWith("--frontend="));
const FRONTEND = FRONTEND_ARG ? resolve(FRONTEND_ARG.slice(11)) : join(ROOT, "custom_components", "adaptive_areas", "frontend");
const MODULES = ["adaptive-areas-loader.js", "aa-entity-picker.js", "adaptive-areas-panel.js"];
const CHROME = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const CDP_TIMEOUT_ARG = process.argv.find((a) => a.startsWith("--cdp-timeout="));
const CDP_TIMEOUT_MS = Number(CDP_TIMEOUT_ARG ? CDP_TIMEOUT_ARG.slice(14) : process.env.AA_CDP_TIMEOUT_MS || 30000);
const VERBOSE = process.argv.includes("--verbose") || process.env.AA_HARNESS_VERBOSE === "1";
const DELAY_MS = 1500;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const results = [];
const progress = { group: "start", lastCheck: "(none)" };
const context = () => `group: ${progress.group}, last check: ${progress.lastCheck}`;
function check(name, pass, detail = "") {
  results.push({ name, pass: Boolean(pass), detail });
  progress.lastCheck = name;
  if (!pass) console.log(`FAIL ${name}${detail ? ` – ${detail}` : ""}`);
  else if (VERBOSE) console.log(`PASS ${name}`);
}

function fixtures() {
  const read = (name) => JSON.parse(readFileSync(join(FIXTURES, name), "utf8"));
  const flatten = (node, prefix) => Object.entries(node).reduce((out, [key, value]) => (value && typeof value === "object" ? { ...out, ...flatten(value, `${prefix}${key}.`) } : { ...out, [`${prefix}${key}`]: value }), {});
  const texts = (lang) => flatten(JSON.parse(readFileSync(join(ROOT, "custom_components/adaptive_areas/dashboard_texts", `${lang}.json`), "utf8")), "component.adaptive_areas.dashboard.");
  const en = texts("en");
  return {
    overview: read("get_overview.admin.json"),
    area: read("get_area.admin.json"),
    config: read("get_area_configuration.admin.json"),
    global: read("get_global_configuration.admin.json"),
    translations: { en, de: { ...en, ...texts("de") } },
  };
}

// Static server with the headers of Home Assistant's static path for the panel
// (StaticPathConfig(cache_headers=False): ETag and Last-Modified, no Cache-Control).
const server = { delays: {}, requests: [] };
const FIXTURE_JSON = JSON.stringify(fixtures());
const http = createServer(async (req, res) => {
  const path = new URL(req.url, "http://127.0.0.1").pathname;
  const noStore = { "Cache-Control": "no-store" };
  if (path === "/") return res.writeHead(200, { ...noStore, "Content-Type": "text/html; charset=utf-8" }).end(readFileSync(join(HARNESS, "cold-start.html")));
  if (path === "/harness/harness.js") return res.writeHead(200, { ...noStore, "Content-Type": "text/javascript" }).end(readFileSync(join(HARNESS, "harness.js")));
  if (path === "/fixtures.json") return res.writeHead(200, { ...noStore, "Content-Type": "application/json" }).end(FIXTURE_JSON);
  const name = path.startsWith("/adaptive_areas_panel/") ? path.slice(22) : null;
  if (!name || !MODULES.includes(name)) return res.writeHead(404).end();
  const file = join(FRONTEND, name);
  const stat = statSync(file);
  const etag = `"${stat.size.toString(16)}-${Math.floor(stat.mtimeMs).toString(16)}"`;
  const entry = { name, status: 0, delayed: 0 };
  server.requests.push(entry);
  const delay = server.delays[name] || 0;
  if (delay) {
    await sleep(delay);
    entry.delayed = delay;
  }
  if (req.headers["if-none-match"] === etag) {
    entry.status = 304;
    return res.writeHead(304, { ETag: etag }).end();
  }
  entry.status = 200;
  res.writeHead(200, { "Content-Type": "text/javascript", ETag: etag, "Last-Modified": stat.mtime.toUTCString() }).end(readFileSync(file));
});

async function waitUntil(browser, expression, timeout = 8000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (await browser.evaluate(expression)) return true;
    await sleep(25);
  }
  return false;
}

let documentNumber = 0;
async function openDocument(browser, port) {
  documentNumber += 1;
  server.requests = [];
  const marker = `?doc=${documentNumber}`;
  await browser.send("Page.navigate", { url: `http://127.0.0.1:${port}/${marker}` });
  const ready = await waitUntil(browser, `location.search === ${JSON.stringify(marker)} && document.readyState === "complete" && Boolean(window.__aaCold)`);
  if (!ready) throw new Error(`cold start page not ready (${context()})`);
}

const record = (browser, index = -1) => browser.evaluate(`JSON.parse(JSON.stringify(window.__aaCold.records.at(${index})))`);
const calls = (browser, type) => browser.evaluate(`window.__aaCold.hass.__state.calls.filter((c) => c === ${JSON.stringify(type)}).length`);
const activeSubscriptions = (browser) => browser.evaluate(`window.__aaCold.hass.__activeSubscriptions()`);
const listeners = (browser) => browser.evaluate(`[window.__aaCold.hass.__listenerCount("ready"), window.__aaCold.hass.__listenerCount("disconnected")]`);
const dashboard = (browser) => waitUntil(browser, `document.querySelector("#stage adaptive-areas-panel [data-overview]") !== null`);
const timing = (r) => `load resolved ${r.loadResolvedAt - r.loadStartAt} ms, defined ${r.upgradedAt !== undefined ? `${r.upgradedAt - r.loadStartAt} ms` : "-"}, dashboard ${r.dashboardAt !== undefined ? `${r.dashboardAt - r.loadStartAt} ms` : "not shown"}`;
const timings = [];

// Checks shared by every cold document: early creation, take-over and one initialisation.
async function coldStart(browser, label, options = {}) {
  await browser.evaluate(`window.__aaCold.start(${JSON.stringify(options)}).then(() => true)`);
  const shown = await dashboard(browser);
  const r = await record(browser);
  timings.push(`${label}: ${timing(r)}`);
  check(`${label}: element is created before the custom element is defined`, r.definedAtLoad === false && r.definedAtCreate === false, JSON.stringify(r));
  check(`${label}: hass, panel, narrow and route are assigned before the definition`, r.upgradedAtAppend === false && ["panel", "hass", "narrow", "route"].every((key) => r.ownBeforeAppend.includes(key)), JSON.stringify(r.ownBeforeAppend));
  // A property with a setter on the class must reach it (no own property left that hides it);
  // properties without a setter keep their value as plain properties.
  const taken = await browser.evaluate(`(() => { const el = window.__aaCold.el, p = window.__aaCold.records.at(-1).props;
    const setter = (k) => { for (let o = Object.getPrototypeOf(el); o; o = Object.getPrototypeOf(o)) { const d = Object.getOwnPropertyDescriptor(o, k); if (d) return Boolean(d.set); } return false; };
    const keys = ["panel", "hass", "narrow", "route"];
    return { setters: keys.filter(setter), hidden: keys.filter((k) => setter(k) && Object.prototype.hasOwnProperty.call(el, k)),
      hass: el._hass === window.__aaCold.hass, panel: el.panel === p.panel, narrow: el.narrow === false, route: el.route === p.route }; })()`);
  check(`${label}: all properties assigned before the definition are taken over`, taken.setters.includes("hass") && taken.hidden.length === 0 && taken.hass && taken.panel && taken.narrow && taken.route, JSON.stringify(taken));
  check(`${label}: dashboard appears without a further navigation`, shown, timing(r));
  const counts = { texts: await calls(browser, "adaptive_areas/get_dashboard_texts"), overview: await calls(browser, "adaptive_areas/get_overview"), config: await calls(browser, "adaptive_areas/get_area_configuration") };
  check(`${label}: exactly one regular initialisation`, counts.texts === 1 && counts.overview === 1 && counts.config === 1, JSON.stringify(counts));
  const subs = await activeSubscriptions(browser), [ready, disconnected] = await listeners(browser);
  check(`${label}: exactly one subscription and one connection listener each`, subs === 1 && ready === 1 && disconnected === 1, JSON.stringify({ subs, ready, disconnected }));
  return r;
}

async function firstDocument(browser, port) {
  await openDocument(browser, port);
  await coldStart(browser, "CS1 new profile, new document");
  check("CS1 every module came from the server", MODULES.every((name) => server.requests.some((q) => q.name === name && q.status === 200)), JSON.stringify(server.requests));

  // A later hass from Home Assistant reaches the setter and does not reload the panel.
  const later = await browser.evaluate(`(() => { const el = window.__aaCold.el, next = { ...window.__aaCold.hass };
    el.hass = next; return { setter: el._hass === next, own: Object.prototype.hasOwnProperty.call(el, "hass") }; })()`);
  await sleep(100);
  check("CS2 a later hass assignment reaches the setter without a reload", later.setter && !later.own && (await calls(browser, "adaptive_areas/get_overview")) === 1, JSON.stringify(later));

  // Disconnect and connect the same element again (Home Assistant's hidden-tab suspend).
  await browser.evaluate(`(() => { window.__aaCold.el.remove(); return true; })()`);
  const detached = await activeSubscriptions(browser);
  await browser.evaluate(`(() => { document.getElementById("stage").appendChild(window.__aaCold.el); return true; })()`);
  const back = await dashboard(browser) && (await waitUntil(browser, `window.__aaCold.hass.__activeSubscriptions() === 1`));
  const [ready, disconnected] = await listeners(browser);
  const overview = await calls(browser, "adaptive_areas/get_overview");
  check("CS3 reconnecting the element loads once and subscribes once", detached === 0 && back && overview === 2 && ready === 1 && disconnected === 1, JSON.stringify({ detached, back, overview, ready, disconnected }));

  // Navigation inside the panel is unchanged.
  await browser.evaluate(`(() => { document.querySelector('#stage [data-tab="areas"]')?.click(); return true; })()`);
  const areas = await waitUntil(browser, `document.querySelector('#stage [data-tab="areas"][aria-selected="true"]') !== null && document.querySelector("#stage [data-overview]") === null`);
  await browser.evaluate(`(() => { document.querySelector('#stage [data-tab="dashboard"]')?.click(); return true; })()`);
  const home = await waitUntil(browser, `document.querySelector('#stage [data-tab="dashboard"][aria-selected="true"]') !== null && document.querySelector("#stage [data-overview]") !== null`);
  check("CS4 tab navigation to the configuration and back to the dashboard", areas && home, JSON.stringify({ areas, home }));

  // Home Assistant switches back to the panel in the same document: the element is now defined.
  const overviewBefore = await calls(browser, "adaptive_areas/get_overview");
  await browser.evaluate(`window.__aaCold.remount().then(() => true)`);
  const shown = await dashboard(browser);
  const r = await record(browser);
  timings.push(`CS5 same document, panel opened again: ${timing(r)}`);
  const own = r.ownBeforeAppend;
  const overviewAfter = await calls(browser, "adaptive_areas/get_overview");
  const subs = await activeSubscriptions(browser), [ready2, disconnected2] = await listeners(browser);
  check("CS5 element created after the definition uses the setter directly", r.definedAtLoad && r.definedAtCreate && r.upgradedAtAppend && !own.includes("hass"), JSON.stringify(r));
  check("CS5 panel opened again shows the dashboard with one load and one subscription", shown && overviewAfter - overviewBefore === 1 && subs === 1 && ready2 === 1 && disconnected2 === 1, JSON.stringify({ shown, overviewBefore, overviewAfter, subs, ready2, disconnected2 }));
}

async function cachedDocument(browser, port) {
  await openDocument(browser, port);
  await coldStart(browser, "CS6 new document with browser cache");
  const fetched = server.requests.filter((q) => q.status === 200).map((q) => q.name);
  check("CS6 modules come from the browser cache (no full download)", fetched.length === 0, JSON.stringify(server.requests));
}

async function delayedModule(browser, port, name, label) {
  await browser.send("Network.setCacheDisabled", { cacheDisabled: true });
  server.delays = { [name]: DELAY_MS };
  try {
    await openDocument(browser, port);
    const r = await coldStart(browser, label);
    const delayed = server.requests.some((q) => q.name === name && q.delayed === DELAY_MS && q.status === 200);
    check(`${label}: the module was delivered late and the element was defined after it`, delayed && r.upgradedAt - r.loadStartAt >= DELAY_MS - 100, JSON.stringify({ delayed, r }));
  } finally {
    server.delays = {};
    await browser.send("Network.setCacheDisabled", { cacheDisabled: false });
  }
}

async function delayedBackend(browser, port) {
  await openDocument(browser, port);
  const r = await coldStart(browser, "CS9 delayed get_overview", { latency: { "adaptive_areas/get_overview": DELAY_MS } });
  check("CS9 delayed get_overview: loading state first, dashboard after the answer", r.firstSpinnerAt !== undefined && r.dashboardAt !== undefined && r.firstSpinnerAt < r.dashboardAt && r.dashboardAt - r.loadStartAt >= DELAY_MS - 100, JSON.stringify(r));
}

let browser = null;
installSignalHandlers(async () => {
  await browser?.cleanup();
  http.close();
});
try {
  await new Promise((r) => http.listen(0, "127.0.0.1", r));
  const port = http.address().port;
  browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: CDP_TIMEOUT_MS, context });
  await browser.send("Network.enable");
  console.log(`Cold start harness: Chromium pid ${browser.pid}, DevTools port ${browser.port}, HTTP port ${port}, CDP timeout ${CDP_TIMEOUT_MS} ms, frontend ${FRONTEND}`);
  const GROUPS = [
    ["new document", () => firstDocument(browser, port)],
    ["cached document", () => cachedDocument(browser, port)],
    ["delayed picker", () => delayedModule(browser, port, "aa-entity-picker.js", "CS7 delayed aa-entity-picker.js")],
    ["delayed panel", () => delayedModule(browser, port, "adaptive-areas-panel.js", "CS8 delayed adaptive-areas-panel.js")],
    ["delayed backend", () => delayedBackend(browser, port)],
  ];
  for (const [index, [name, run]] of GROUPS.entries()) {
    progress.group = name;
    const before = results.length, failedBefore = results.filter((r) => !r.pass).length;
    const started = Date.now();
    await run();
    console.log(`[${index + 1}/${GROUPS.length}] ${name}: ${results.length - before} checks, ${results.filter((r) => !r.pass).length - failedBefore} failed (${((Date.now() - started) / 1000).toFixed(1)} s)`);
  }
  progress.group = "final";
  check("no JavaScript errors", browser.errors.length === 0, browser.errors.slice(0, 3).join(" | "));
  for (const line of timings) console.log(`timing ${line}`);
  const failed = results.filter((r) => !r.pass);
  console.log(`${results.length - failed.length}/${results.length} passed`);
  if (failed.length) process.exitCode = 1;
} catch (error) {
  const infrastructure = error instanceof HarnessError;
  console.error(`${infrastructure ? "HARNESS ERROR" : "TEST ABORTED"}: ${error.message}${infrastructure ? "" : ` (${context()})`}`);
  console.error(`checks so far: ${results.filter((r) => r.pass).length} passed, ${results.filter((r) => !r.pass).length} failed`);
  process.exitCode = infrastructure ? 2 : 1;
} finally {
  if (browser?.errors.length) console.log("JS_ERRORS:", browser.errors.slice(0, 5).join(" | "));
  await browser?.cleanup();
  http.close();
}
