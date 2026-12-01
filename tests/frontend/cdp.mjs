// Chrome DevTools Protocol session and browser lifecycle for the browser harness
// (test-only, no npm dependencies).
//
// Guarantees:
// - every CDP command has a time limit; a command without an answer (also a
//   Runtime.evaluate of a promise that never settles) fails with HarnessError("timeout");
// - all pending commands are rejected when the WebSocket closes or Chromium exits;
// - an unexpected JavaScript dialog (alert, confirm, prompt, beforeunload) fails the
//   pending and every later command with HarnessError("dialog") and is dismissed;
// - cleanup is idempotent: it closes the socket, ends Chromium (SIGTERM, then SIGKILL)
//   and removes the temporary profile.
//
// Error messages name the CDP method and the harness context (group and last check).

import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

export class HarnessError extends Error {
  constructor(kind, message) {
    super(message);
    this.name = "HarnessError";
    this.kind = kind;
  }
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// One CDP session over an open WebSocket-like object (send, close, addEventListener).
export function createCdpSession(ws, { timeoutMs, context = () => "" }) {
  let nextId = 0;
  let fatal = null;
  const pending = new Map();
  const listeners = new Set();
  const where = () => {
    const text = context();
    return text ? ` (${text})` : "";
  };

  const rejectAll = (error) => {
    for (const [id, entry] of pending) {
      clearTimeout(entry.timer);
      pending.delete(id);
      entry.reject(error);
    }
  };
  const fail = (error) => {
    if (!fatal) fatal = error;
    rejectAll(error);
  };

  ws.addEventListener("message", (message) => {
    let data;
    try {
      data = JSON.parse(message.data);
    } catch {
      return;
    }
    if (data.id !== undefined && pending.has(data.id)) {
      const entry = pending.get(data.id);
      clearTimeout(entry.timer);
      pending.delete(data.id);
      if (data.error) entry.reject(new HarnessError("protocol", `CDP ${entry.method} failed: ${JSON.stringify(data.error)}${where()}`));
      else entry.resolve(data.result);
      return;
    }
    if (data.method === "Page.javascriptDialogOpening") {
      const { type, message: text } = data.params || {};
      fail(new HarnessError("dialog", `Unexpected JavaScript ${type} dialog "${text}"${where()}`));
      // Dismiss it so that Chromium can be closed; no answer is awaited.
      try {
        ws.send(JSON.stringify({ id: ++nextId, method: "Page.handleJavaScriptDialog", params: { accept: false } }));
      } catch {
        /* the socket may already be closed */
      }
    }
    for (const listener of listeners) listener(data);
  });
  ws.addEventListener("close", () => fail(new HarnessError("connection", `CDP connection closed${where()}`)));
  ws.addEventListener("error", () => fail(new HarnessError("connection", `CDP connection error${where()}`)));

  const send = (method, params = {}) => {
    if (fatal) return Promise.reject(fatal);
    return new Promise((resolve, reject) => {
      const id = ++nextId;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new HarnessError("timeout", `CDP ${method} got no answer within ${timeoutMs} ms${where()}`));
      }, timeoutMs);
      pending.set(id, { method, resolve, reject, timer });
      try {
        ws.send(JSON.stringify({ id, method, params }));
      } catch (error) {
        clearTimeout(timer);
        pending.delete(id);
        reject(new HarnessError("connection", `CDP ${method} could not be sent: ${error.message}${where()}`));
      }
    });
  };

  const evaluate = async (expression) => {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };

  return {
    send,
    evaluate,
    fail,
    onEvent: (listener) => listeners.add(listener),
    pendingCount: () => pending.size,
    close: () => {
      // Regular end: pending commands are rejected, timers removed.
      fail(new HarnessError("closed", `CDP session closed${where()}`));
    },
  };
}

// Read the port that Chromium chose for --remote-debugging-port=0.
async function readDevToolsPort(profile, proc, startupTimeoutMs, spawnFailure) {
  const file = join(profile, "DevToolsActivePort");
  const deadline = Date.now() + startupTimeoutMs;
  while (Date.now() < deadline) {
    if (spawnFailure()) throw new HarnessError("startup", `Chromium could not be started: ${spawnFailure().message}`);
    if (proc.exitCode !== null || proc.signalCode !== null) {
      throw new HarnessError("startup", `Chromium exited during start (code ${proc.exitCode}, signal ${proc.signalCode})`);
    }
    try {
      const port = Number(readFileSync(file, "utf8").split("\n")[0]);
      if (Number.isInteger(port) && port > 0) return port;
    } catch {
      /* not written yet */
    }
    await wait(50);
  }
  throw new HarnessError("startup", `Chromium did not report its DevTools port within ${startupTimeoutMs} ms`);
}

export async function launchChrome({ chrome, cdpTimeoutMs, startupTimeoutMs = 20000, context = () => "" }) {
  const profile = mkdtempSync(join(tmpdir(), "aa-harness-"));
  const proc = spawn(chrome, [
    "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars", "--no-first-run",
    "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank",
  ], { stdio: "ignore" });
  let closing = false;
  let session = null;
  let spawnError = null;
  let ws = null;
  const exited = new Promise((resolve) => proc.once("exit", resolve));
  proc.once("error", (error) => { spawnError = error; });
  proc.once("exit", (code, signal) => {
    if (!closing && session) session.fail(new HarnessError("browser-exit", `Chromium exited unexpectedly (code ${code}, signal ${signal})${context() ? ` (${context()})` : ""}`));
  });

  const cleanup = async () => {
    if (closing) return;
    closing = true;
    session?.close();
    try { ws?.close(); } catch { /* ignore */ }
    if (!spawnError && proc.exitCode === null && proc.signalCode === null) {
      proc.kill("SIGTERM");
      const ended = await Promise.race([exited.then(() => true), wait(5000).then(() => false)]);
      if (!ended) {
        proc.kill("SIGKILL");
        await exited;
      }
    }
    // Chromium helper processes can still write into the profile for a moment after
    // the main process has exited (ENOTEMPTY); Node retries the removal for that case.
    rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  };

  try {
    const port = await readDevToolsPort(profile, proc, startupTimeoutMs, () => spawnError);
    let page = null;
    const deadline = Date.now() + startupTimeoutMs;
    while (!page && Date.now() < deadline) {
      try {
        const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
        page = targets.find((target) => target.type === "page") || null;
      } catch {
        /* DevTools HTTP endpoint not ready yet */
      }
      if (!page) await wait(100);
    }
    if (!page) throw new HarnessError("startup", `No DevTools page target on port ${port} within ${startupTimeoutMs} ms`);
    ws = new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new HarnessError("startup", "CDP WebSocket did not open")), startupTimeoutMs);
      ws.addEventListener("open", () => { clearTimeout(timer); resolve(); });
      ws.addEventListener("error", () => { clearTimeout(timer); reject(new HarnessError("startup", "CDP WebSocket could not be opened")); });
    });
    session = createCdpSession(ws, { timeoutMs: cdpTimeoutMs, context });
    const errors = [];
    session.onEvent((data) => {
      if (data.method === "Runtime.exceptionThrown") {
        const details = data.params.exceptionDetails;
        errors.push(details.exception?.description || details.text);
      } else if (data.method === "Runtime.consoleAPICalled" && data.params.type === "error") {
        errors.push(data.params.args.map((arg) => arg.value ?? arg.description).join(" "));
      }
    });
    await session.send("Page.enable");
    await session.send("Runtime.enable");
    return {
      send: session.send,
      evaluate: session.evaluate,
      errors,
      cleanup,
      pid: proc.pid,
      port,
      profile,
      process: proc,
      pendingCount: session.pendingCount,
    };
  } catch (error) {
    await cleanup();
    throw error;
  }
}

// Run cleanup once on SIGINT or SIGTERM and exit with 128 + signal number.
export function installSignalHandlers(cleanup, log = (line) => console.error(line)) {
  const handle = (signal, code) => {
    log(`Interrupted by ${signal}; closing Chromium.`);
    Promise.resolve(cleanup()).finally(() => process.exit(code));
  };
  process.once("SIGINT", () => handle("SIGINT", 130));
  process.once("SIGTERM", () => handle("SIGTERM", 143));
}
