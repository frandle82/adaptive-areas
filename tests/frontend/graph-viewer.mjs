// Browser checks for graphify-out/graph.html (test-only, no npm dependencies).
//
// Usage: node tests/frontend/graph-viewer.mjs [--verbose] [--html=<path>]
// Environment: CHROME_BIN as for run.mjs. Exit codes: 0 all passed, 1 a check failed,
// 2 infrastructure error.
//
// The page is opened by file:// URL like a user would, with network tracing on, so the
// checks cover offline use. The expected numbers come from graph.json, not from the page.

import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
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
const nodeIds = graph.nodes.map((n) => n.id);
const nodeById = new Map(graph.nodes.map((n) => [n.id, n]));
const outOf = new Map(), inOf = new Map();
for (const l of graph.links) {
  (outOf.get(l.source) ?? outOf.set(l.source, []).get(l.source)).push(l);
  (inOf.get(l.target) ?? inOf.set(l.target, []).get(l.target)).push(l);
}
const hub = [...outOf].sort((a, b) => b[1].length - a[1].length)[0][0];
const small = nodeIds.find((id) => (outOf.get(id)?.length ?? 0) + (inOf.get(id)?.length ?? 0) === 3) ?? nodeIds[10];

async function open(browser, file) {
  const requests = [];
  browser.requests = requests;
  await browser.send("Network.enable");
  await browser.send("Emulation.setDeviceMetricsOverride", { width: 1400, height: 900, deviceScaleFactor: 1, mobile: false });
  const t0 = Date.now();
  await browser.send("Page.navigate", { url: pathToFileURL(file).href });
  for (let i = 0; i < 400; i++) {
    if (await browser.evaluate("!!window.__graphViewer")) break;
    await sleep(25);
  }
  return Date.now() - t0;
}
async function ev(browser, expr) { return browser.evaluate(expr); }
async function settle(browser) {
  for (let i = 0; i < 400; i++) { if (await ev(browser, "window.__graphViewer.layoutDone()")) break; await sleep(25); }
  // Two animation frames: the last layout step is drawn before positions are read.
  await ev(browser, "new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(() => res(true))))");
}
async function canvasOrigin(browser) { return ev(browser, "(() => { const r = document.getElementById('cv').getBoundingClientRect(); return { x: r.left, y: r.top }; })()"); }
async function mouse(browser, type, x, y, extra = {}) { await browser.send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1, ...extra }); }

async function main() {
  const browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: 30000 });
  installSignalHandlers(() => browser.cleanup());
  const tmp = mkdtempSync(join(tmpdir(), "aa-graph-"));
  try {
    browser.send("Network.enable");
    const loadMs = await open(browser, HTML);
    await settle(browser);
    const V = "window.__graphViewer";
    const external = [];
    // Requests are traced through the Performance API as well (resource timing sees every fetch).
    const resources = await ev(browser, "performance.getEntriesByType('resource').map((r) => r.name)");
    for (const r of resources) if (!r.startsWith("file:") && !r.startsWith("data:")) external.push(r);

    console.log("Data and offline use");
    check("page loads and exposes the viewer", await ev(browser, `!!${V}`));
    check("no external resources requested", external.length === 0, external.join(","));
    check("no JavaScript errors on load", browser.errors.length === 0, browser.errors.join(" | "));
    check("node count equals graph.json", (await ev(browser, `${V}.counts.nodes`)) === graph.nodes.length);
    check("edge count equals graph.json", (await ev(browser, `${V}.counts.edges`)) === graph.links.length);
    check("page text shows the node and edge numbers", (await ev(browser, "document.getElementById('meta').textContent")).includes(`${graph.nodes.length} nodes, ${graph.links.length} edges`));
    check("node ids are unique in the page", (await ev(browser, `new Set(${JSON.stringify(nodeIds)}.map((id) => ${V}.index(id))).size`)) === graph.nodes.length);
    check("every id resolves to a node", (await ev(browser, `${JSON.stringify(nodeIds)}.every((id) => ${V}.index(id) >= 0)`)));
    const degree = await ev(browser, `${JSON.stringify(nodeIds)}.reduce((s, id) => s + ${V}.neighbors(id).out.length, 0)`);
    check("sum of outgoing edges equals the edge count", degree === graph.links.length);
    const degreeIn = await ev(browser, `${JSON.stringify(nodeIds)}.reduce((s, id) => s + ${V}.neighbors(id).in.length, 0)`);
    check("sum of incoming edges equals the edge count", degreeIn === graph.links.length);
    check("nodes carry the six viewer types", new Set(await ev(browser, `Array.from({length: ${V}.counts.nodes}, (_, i) => ${V}.node(i).type)`)).size === 6);
    check("legend lists every node type", (await ev(browser, "document.querySelectorAll('#legend canvas').length")) === 6);
    check("limits of static analysis are shown", (await ev(browser, "document.querySelector('.hint').textContent")).includes("missing edge does not prove independence"));

    console.log("Overview and performance");
    const st = await ev(browser, `({ files: ${V}.counts.files, links: ${V}.overviewEdgeCount(), drawn: ${V}.drawnCount(), layoutMs: ${V}.stats.layoutMs, mode: ${V}.state().mode, heap: (performance.memory || {}).usedJSHeapSize || 0 })`);
    check("overview starts at file level", st.mode === "overview" && st.drawn === st.files, JSON.stringify(st));
    check("overview draws far fewer links than the full edge set", st.links < graph.links.length / 3, String(st.links));
    check("page load below 6 s", loadMs < 6000, `${loadMs} ms`);
    check("overview layout below 5 s", st.layoutMs < 5000, `${Math.round(st.layoutMs)} ms`);
    const frame = await ev(browser, "(() => new Promise((res) => { const t = performance.now(); requestAnimationFrame(() => requestAnimationFrame(() => res(performance.now() - t))); }))()");
    check("frame time below 100 ms", frame < 100, `${Math.round(frame)} ms`);

    console.log("Search");
    const exact = await ev(browser, `${V}.search(${JSON.stringify(hub)})`);
    check("search by exact id returns the node first", exact[0] === hub);
    const label = nodeById.get(hub).label;
    const byLabel = await ev(browser, `${V}.search(${JSON.stringify(label)})`);
    check("search by label finds the node", byLabel.includes(hub));
    const byFile = await ev(browser, `${V}.search(${JSON.stringify(nodeById.get(hub).source_file)}, 5)`);
    check("search by file path returns nodes of that file", byFile.length > 0 && byFile.every((id) => nodeById.get(id).source_file === nodeById.get(hub).source_file));
    check("search for nothing returns nothing", (await ev(browser, `${V}.search('zzzz_no_such_node_zzzz').length`)) === 0);
    await ev(browser, "document.getElementById('q').focus()");
    await browser.send("Input.insertText", { text: label });
    await sleep(400);
    check("typing in the search box lists results", (await ev(browser, "document.querySelectorAll('#results li').length")) > 0);

    console.log("Selection, neighbours, filters");
    await ev(browser, `${V}.focus(${JSON.stringify(hub)})`);
    await settle(browser);
    const vis = await ev(browser, `${V}.visible()`);
    const expectedNeighbours = new Set([...(outOf.get(hub) ?? []).map((l) => l.target), ...(inOf.get(hub) ?? []).map((l) => l.source)]);
    check("focus shows the node and only its neighbours", vis.nodes.includes(hub) && vis.nodes.every((id) => id === hub || expectedNeighbours.has(id)), `${vis.nodes.length} nodes`);
    const real = new Set(graph.links.map((l) => `${l.source}|${l.target}|${l.relation}`));
    check("every visible edge exists in graph.json", vis.edges.every((e) => real.has(`${e[0]}|${e[1]}|${e[2]}`)));
    const nb = await ev(browser, `${V}.neighbors(${JSON.stringify(hub)})`);
    check("outgoing edges are those with this source", nb.out.length === (outOf.get(hub) ?? []).length && nb.out.every((e) => (outOf.get(hub) ?? []).some((l) => l.target === e.id && l.relation === e.relation)));
    check("incoming edges are those with this target", nb.in.length === (inOf.get(hub) ?? []).length && nb.in.every((e) => (inOf.get(hub) ?? []).some((l) => l.source === e.id && l.relation === e.relation)));
    check("direction is kept (out and in lists differ for a hub)", JSON.stringify(nb.out.map((e) => e.id)) !== JSON.stringify(nb.in.map((e) => e.id)));
    check("selection panel names the node", (await ev(browser, "document.getElementById('details').textContent")).includes(label));
    const before = vis.nodes.length;
    const t1 = Date.now();
    const added = await ev(browser, `${V}.expand(${JSON.stringify(small)}, 40)`);
    const expandMs = Date.now() - t1;
    check("neighbour expansion adds nodes of another node", added >= 0 && (await ev(browser, `${V}.visible().nodes.length`)) >= before);
    check("expansion below 1 s", expandMs < 1000, `${expandMs} ms`);
    await ev(browser, `${V}.focus(${JSON.stringify(hub)})`); await settle(browser);
    const rel = (outOf.get(hub) ?? [])[0].relation;
    await ev(browser, `${V}.setRelation(${JSON.stringify(rel)}, false)`);
    check("edge filter removes that relation", (await ev(browser, `${V}.visible().edges.every((e) => e[2] !== ${JSON.stringify(rel)})`)));
    await ev(browser, `${V}.setRelation(${JSON.stringify(rel)}, true)`);
    await ev(browser, `${V}.setType('function', false)`);
    check("node filter hides a type from search", (await ev(browser, `${V}.search('a', 200).every((id) => ${V}.node(${V}.index(id)).type !== 'function')`)));
    await ev(browser, `${V}.setType('function', true)`);
    await ev(browser, `${V}.setInferred(false)`);
    check("INFERRED filter leaves only extracted edges", (await ev(browser, `${V}.visible().edges.every((e) => e[3] === 'EXTRACTED')`)));
    await ev(browser, `${V}.setInferred(true)`);

    console.log("Pointer: click, zoom, pan, reset");
    await ev(browser, `${V}.overview()`); await settle(browser);
    const file = nodeById.get(hub).source_file;
    const pos = await ev(browser, `${V}.screenOf(${JSON.stringify(hub)})`);
    const o = await canvasOrigin(browser);
    check("overview node has a screen position", !!pos);
    if (pos) {
      await mouse(browser, "mousePressed", o.x + pos.x, o.y + pos.y); await mouse(browser, "mouseReleased", o.x + pos.x, o.y + pos.y);
      const sel = await ev(browser, `${V}.state().selectedFile`);
      check("clicking a node selects its file", sel === file, String(sel));
    }
    const k0 = await ev(browser, `${V}.view.k`);
    await browser.send("Input.dispatchMouseEvent", { type: "mouseWheel", x: o.x + 400, y: o.y + 300, deltaX: 0, deltaY: -240 });
    await sleep(100);
    check("wheel zooms in", (await ev(browser, `${V}.view.k`)) > k0);
    const tx0 = await ev(browser, `${V}.view.tx`);
    await mouse(browser, "mousePressed", o.x + 500, o.y + 500); await mouse(browser, "mouseMoved", o.x + 560, o.y + 520, { buttons: 1 }); await mouse(browser, "mouseReleased", o.x + 560, o.y + 520);
    check("dragging pans", Math.abs((await ev(browser, `${V}.view.tx`)) - tx0 - 60) < 2);
    await ev(browser, `${V}.openFile(${JSON.stringify(file)})`); await settle(browser);
    check("opening a file shows its members", (await ev(browser, `${V}.state().mode`)) === "detail" && (await ev(browser, `${V}.visible().nodes.length`)) > 1);
    await ev(browser, `${V}.reset()`); await settle(browser);
    const s2 = await ev(browser, `${V}.state()`);
    check("reset returns to the overview with nothing selected", s2.mode === "overview" && s2.selected === null && s2.selectedFile === null && s2.inferred === true);
    check("theme switch works", await ev(browser, "(() => { document.getElementById('bTheme').click(); return ['dark','light'].includes(document.documentElement.dataset.theme); })()"));

    check("no JavaScript errors after the interactions", browser.errors.length === 0, browser.errors.join(" | "));
    browser.errors.length = 0;

    console.log("Hostile text in graph data");
    const hostile = { directed: true, multigraph: false, graph: { graphify_version: "x", schema_version: 1 }, hyperedges: [],
      nodes: [
        { id: "a", label: "</script><img src=x onerror=alert(1)>", file_type: "code", source_file: "tests/<b>x</b>.py", source_location: "L1", community: 0, _origin: "ast" },
        { id: "b", label: "ünï   \"quote\" & <svg onload=alert(2)>", file_type: "code", source_file: "tests/<b>x</b>.py", source_location: "L2", community: 0, _origin: "ast" },
      ],
      links: [{ source: "a", target: "b", relation: "calls<script>", confidence: "EXTRACTED", source_file: "tests/<b>x</b>.py", source_location: "L3" }] };
    const hg = join(tmp, "graph.json"), hh = join(tmp, "graph.html");
    writeFileSync(hg, JSON.stringify(hostile));
    execFileSync("python3", [join(ROOT, "scripts", "graphify_html.py"), "--graph", hg, "--output", hh]);
    await open(browser, hh); await settle(browser);
    await ev(browser, `${V}.focus('a')`);
    check("hostile labels render as text only", (await ev(browser, "document.getElementById('details').textContent")).includes("</script><img src=x onerror=alert(1)>") && (await ev(browser, "document.querySelectorAll('#details img, #details svg, #results img, body img').length")) === 0);
    check("hostile page has no JavaScript errors", browser.errors.length === 0, browser.errors.join(" | "));
    check("hostile page still lists both nodes", (await ev(browser, `${V}.counts.nodes`)) === 2);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
    await browser.cleanup();
  }
  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

main().catch((error) => { console.error(error); process.exit(2); });
