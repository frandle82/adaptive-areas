// Negative tests for the browser harness infrastructure (tests/frontend/cdp.mjs and
// the lifecycle of run.mjs). Test-only, no npm dependencies.
//
// Usage: node tests/frontend/runner-selftest.mjs   (exit 0 when every scenario passes)
//
// Failure situations are simulated in a controlled way: a fake WebSocket for missing
// answers and lost connections, a real Chromium for process, promise and dialog
// cases, and run.mjs as a child process for signals, exit codes and CLI options.

import { spawn } from "node:child_process";
import { existsSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createCdpSession, HarnessError, launchChrome } from "./cdp.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const RUNNER = join(ROOT, "tests", "frontend", "run.mjs");
const PANEL = join(ROOT, "custom_components", "adaptive_areas", "frontend", "adaptive-areas-panel.js");
const CHROME = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const SCENARIO_LIMIT_MS = 120000;
const results = [];

const alive = (pid) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};
const profiles = () => new Set(readdirSync(tmpdir()).filter((name) => name.startsWith("aa-harness-")));
const newProfiles = (before) => [...profiles()].filter((name) => !before.has(name));

class FakeSocket extends EventTarget {
  constructor() {
    super();
    this.sent = [];
  }
  send(text) {
    this.sent.push(JSON.parse(text));
  }
  answer(id, result) {
    this.dispatchEvent(Object.assign(new Event("message"), { data: JSON.stringify({ id, result }) }));
  }
  close() {
    this.dispatchEvent(new Event("close"));
  }
}

const expectReject = async (promise) => {
  try {
    await promise;
  } catch (error) {
    return error;
  }
  throw new Error("expected a rejection");
};

function runRunner(args, { onLine, env = {} } = {}) {
  return new Promise((resolveRun) => {
    const child = spawn(process.execPath, [RUNNER, ...args], { cwd: ROOT, env: { ...process.env, ...env } });
    let out = "";
    const take = (chunk) => {
      const text = chunk.toString();
      out += text;
      for (const line of text.split("\n")) if (line) onLine?.(line, child);
    };
    child.stdout.on("data", take);
    child.stderr.on("data", take);
    child.on("exit", (code, signal) => resolveRun({ code, signal, out }));
  });
}

async function scenario(name, body) {
  const started = Date.now();
  let timer;
  try {
    await Promise.race([
      body(),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`scenario exceeded ${SCENARIO_LIMIT_MS} ms`)), SCENARIO_LIMIT_MS); }),
    ]);
    results.push({ name, pass: true });
    console.log(`PASS ${name} (${Date.now() - started} ms)`);
  } catch (error) {
    results.push({ name, pass: false });
    console.log(`FAIL ${name}: ${error.message}`);
  } finally {
    clearTimeout(timer);
  }
}

const assert = (condition, message) => {
  if (!condition) throw new Error(message);
};
const context = () => "group: selftest, last check: S0";

await scenario("1 successful CDP call", async () => {
  const browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: 10000, context });
  try {
    assert((await browser.evaluate("1 + 1")) === 2, "evaluate returned a wrong value");
    assert(browser.pendingCount() === 0, "a request stayed pending");
  } finally {
    await browser.cleanup();
  }
});

await scenario("2 CDP call without an answer fails after the time limit", async () => {
  const socket = new FakeSocket();
  const session = createCdpSession(socket, { timeoutMs: 150, context });
  const started = Date.now();
  const error = await expectReject(session.send("Runtime.evaluate", { expression: "1" }));
  assert(error instanceof HarnessError && error.kind === "timeout", `wrong error: ${error.message}`);
  assert(error.message.includes("Runtime.evaluate") && error.message.includes("last check: S0"), `message lacks method or context: ${error.message}`);
  assert(Date.now() - started < 1000, "the time limit was not applied");
  assert(session.pendingCount() === 0, "the timed-out request stayed pending");
  // A late answer for the timed-out id is ignored; a new request still works.
  socket.answer(socket.sent[0].id, {});
  const next = session.send("Page.enable");
  socket.answer(socket.sent[1].id, { ok: true });
  assert((await next).ok === true, "a later request did not resolve");
});

await scenario("3 lost connection rejects every pending call", async () => {
  const socket = new FakeSocket();
  const session = createCdpSession(socket, { timeoutMs: 60000, context });
  const first = session.send("Runtime.evaluate", { expression: "1" });
  const second = session.send("Page.enable");
  socket.close();
  for (const error of [await expectReject(first), await expectReject(second)]) {
    assert(error.kind === "connection" && error.message.includes("last check: S0"), `wrong error: ${error.message}`);
  }
  assert(session.pendingCount() === 0, "requests stayed pending");
  const later = await expectReject(session.send("Page.enable"));
  assert(later.kind === "connection", "a request after the loss was accepted");
});

await scenario("4 unexpected Chromium exit rejects the pending call", async () => {
  const before = profiles();
  const browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: 60000, context });
  const pending = browser.evaluate("new Promise(() => {})");
  browser.process.kill("SIGKILL");
  const started = Date.now();
  const error = await expectReject(pending);
  assert(error instanceof HarnessError && ["browser-exit", "connection"].includes(error.kind), `wrong error: ${error.message}`);
  assert(Date.now() - started < 10000, "the rejection came too late");
  await browser.cleanup();
  assert(!alive(browser.pid), "Chromium is still running");
  assert(newProfiles(before).length === 0, "the temporary profile was not removed");
});

await scenario("5 promise that never settles fails with a timeout, the session stays usable", async () => {
  const browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: 800, context });
  try {
    const started = Date.now();
    const error = await expectReject(browser.evaluate("new Promise(() => {})"));
    assert(error.kind === "timeout" && error.message.includes("Runtime.evaluate"), `wrong error: ${error.message}`);
    assert(Date.now() - started < 3000, "the time limit was not applied");
    assert((await browser.evaluate("2")) === 2, "the session did not recover");
    assert(browser.pendingCount() === 0, "a request stayed pending");
  } finally {
    await browser.cleanup();
  }
});

await scenario("6 unexpected JavaScript dialog aborts with type and context", async () => {
  const before = profiles();
  const browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: 10000, context });
  try {
    const error = await expectReject(browser.evaluate("alert('boom')"));
    assert(error.kind === "dialog" && error.message.includes("alert") && error.message.includes("boom") && error.message.includes("last check: S0"), `wrong error: ${error.message}`);
    const later = await expectReject(browser.evaluate("1"));
    assert(later.kind === "dialog", "the run was not stopped after the dialog");
  } finally {
    await browser.cleanup();
  }
  assert(!alive(browser.pid), "Chromium is still running after a dialog");
  assert(newProfiles(before).length === 0, "the temporary profile was not removed");
});

await scenario("7 regular end removes Chromium, profile and pending requests", async () => {
  const before = profiles();
  const browser = await launchChrome({ chrome: CHROME, cdpTimeoutMs: 10000, context });
  assert(existsSync(browser.profile), "no temporary profile was created");
  assert(alive(browser.pid), "Chromium did not start");
  await browser.cleanup();
  await browser.cleanup();
  assert(!alive(browser.pid), "Chromium is still running");
  assert(!existsSync(browser.profile) && newProfiles(before).length === 0, "the temporary profile was not removed");
  assert(browser.pendingCount() === 0, "requests stayed pending");
});

for (const [signal, code] of [["SIGINT", 130], ["SIGTERM", 143]]) {
  await scenario(`8 ${signal} ends the runner with ${code} and closes Chromium`, async () => {
    const before = profiles();
    let pid = null;
    const result = await runRunner([], {
      onLine: (line, child) => {
        const match = line.match(/Chromium pid (\d+)/);
        if (match && pid === null) {
          pid = Number(match[1]);
          setTimeout(() => child.kill(signal), 1500);
        }
      },
    });
    assert(pid !== null, `no start message: ${result.out.slice(0, 300)}`);
    assert(result.code === code, `exit code ${result.code} (signal ${result.signal}), expected ${code}`);
    assert(result.out.includes(`Interrupted by ${signal}`), "no interruption message");
    assert(!alive(pid), "Chromium is still running");
    assert(newProfiles(before).length === 0, "the temporary profile was not removed");
  });
}

await scenario("9 an infrastructure error ends the runner with 2 and cleans up", async () => {
  const before = profiles();
  let pid = null;
  const result = await runRunner(["--cdp-timeout=1"], {
    onLine: (line) => {
      const match = line.match(/Chromium pid (\d+)/);
      if (match) pid = Number(match[1]);
    },
  });
  assert(result.code === 2, `exit code ${result.code}, expected 2: ${result.out.slice(0, 400)}`);
  assert(/HARNESS ERROR: CDP \S+ got no answer within 1 ms \(group: /.test(result.out), `no diagnostic message: ${result.out.slice(0, 400)}`);
  if (pid !== null) assert(!alive(pid), "Chromium is still running");
  assert(newProfiles(before).length === 0, "the temporary profile was not removed");
});

await scenario("10 CLI options --measure, --label and --panel still work", async () => {
  const label = "runner-selftest";
  const outFile = join(ROOT, "tests", "frontend", `measure-${label}.json`);
  try {
    const result = await runRunner(["--measure", `--label=${label}`, `--panel=${PANEL}`]);
    assert(result.code === 0, `exit code ${result.code}: ${result.out.slice(-400)}`);
    assert(result.out.includes(`panel ${PANEL}`), "--panel was not used");
    const measured = JSON.parse(readFileSync(outFile, "utf8"));
    assert(measured && typeof measured === "object", "the measurement file is not JSON");
  } finally {
    rmSync(outFile, { force: true });
  }
});

const failed = results.filter((result) => !result.pass).length;
console.log(`${results.length - failed}/${results.length} runner self-tests passed`);
process.exitCode = failed ? 1 : 0;
