// Browser checks for the native Graphify page graphify-out/graph.html (test-only, no npm packages).
//
// Usage: node tests/frontend/graph-html.mjs [--verbose] [--html=<path>]
// Environment: CHROME_BIN as for run.mjs.
// Exit codes: 0 all passed, 1 a check failed, 2 infrastructure error,
// 3 skipped: the page loads vis-network from a CDN and that is not reachable here.
//
// Graphify 0.9.115 writes an aggregated community view for graphs above 5000 nodes: one node
// per community. The expected numbers come from graph.json, not from the page.

import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { installSignalHandlers, launchChrome } from "./cdp.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const CHROME = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const VERBOSE = process.argv.includes("--verbose");
const HTML_ARG = process.argv.find((a) => a.startsWith("--html="));
const HTML = HTML_ARG ? resolve(HTML_ARG.slice(7)) : join(ROOT, "graphify-out", "graph.html");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let failed = 0, passed = 0;
function check(name, ok, detail = "") {
  if (ok) { passed++; if (VERBOSE) console.log(`  ok   ${name}`); }
  else { failed++; console.log(`  FAIL ${name}${detail ? ` -- ${detail}` : ""}`); }
}

const graph = JSON.parse(readFileSync(join(ROOT, "graphify-out", "graph.json"), "utf8"));
const communities = new Set(graph.nodes.map((n) => n.community));

async function load(browser, offline) {
  await browser.send("Network.enable");
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1400, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.send("Network.setCacheDisabled", { cacheDisabled: true });
  if (offline) await browser.send("Network.emulateNetworkConditions", { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
  await browser.send("Page.navigate", { url: pathToFileURL(HTML).href });
  for (let i = 0; i < 400; i++) {
    try { if (await browser.evaluate("document.readyState === 'complete'")) break; } catch { /* navigating */ }
    await sleep(25);
  }
  await sleep(1500);
}

async function main() {
  const browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: 30000 });
  installSignalHandlers(() => browser.cleanup());
  try {
    console.log("Online (vis-network from the CDN)");
    await load(browser, false);
    if ((await browser.evaluate("typeof vis")) !== "object") {
      console.log("SKIPPED: vis-network could not be loaded (no network); nothing was verified.");
      return 3;
    }
    check("page renders a canvas", (await browser.evaluate("document.querySelectorAll('#graph canvas').length")) >= 1);
    const stats = await browser.evaluate("document.getElementById('stats').textContent");
    check("stats show one node per community", stats.startsWith(`${communities.size} nodes`) && stats.includes(`${communities.size} communities`), stats);
    // With community names Graphify lists them in the side bar; without, the list stays empty.
    const largest = graph.nodes.reduce((all, n) => all.set(n.community_name, (all.get(n.community_name) || 0) + 1), new Map());
    const top = [...largest].sort((a, b) => b[1] - a[1])[0][0];
    check("side bar lists communities by name", await browser.evaluate(`document.body.innerText.includes(${JSON.stringify(top)})`), top);
    check("community nodes use a colour palette", (await browser.evaluate("new Set(RAW_NODES.map((n) => n.color.background)).size")) >= 5);
    const label = await browser.evaluate("document.querySelector('#search') && RAW_NODES[0].label");
    await browser.evaluate(`(() => { const s = document.getElementById('search'); s.value = ${JSON.stringify(String(label).slice(0, 4))}; s.dispatchEvent(new Event('input')); })()`);
    check("search finds a community", (await browser.evaluate("document.querySelectorAll('#search-results .search-item').length")) >= 1);
    await browser.evaluate("document.querySelector('#search-results .search-item').click()");
    check("selecting a result fills the info panel", (await browser.evaluate("document.getElementById('info-content').textContent.length")) > 0);
    check("no JavaScript errors online", browser.errors.length === 0, browser.errors.join(" | "));

    console.log("Offline (known limitation, documented in graphify-out/README.md)");
    browser.errors.length = 0;
    await load(browser, true);
    const offlineVis = await browser.evaluate("typeof vis");
    console.log(`  info: without network vis-network is ${offlineVis}; the page ${offlineVis === "object" ? "works" : "stays blank"}`);
  } finally {
    await browser.cleanup();
  }
  console.log(`\n${passed} passed, ${failed} failed`);
  return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(error); process.exit(2); });
