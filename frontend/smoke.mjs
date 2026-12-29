import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdtemp, readdir, rm } from "node:fs/promises";
import { resolve } from "node:path";
import { setTimeout as wait } from "node:timers/promises";
import { chromium } from "playwright-core";

const root = resolve(import.meta.dirname, "..");
const python = process.env.CP_TEST_PYTHON || resolve(root,
  process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python");
const data = await mkdtemp(resolve(root, ".creatorpilot-smoke-"));
const origin = "http://127.0.0.1:18431";
const key = randomBytes(32).toString("hex");
const env = { ...process.env, CP_DATA: data, CP_ORIGIN: origin, CP_OWNER_KEY: key, CP_MODE: "mock" };
const api = spawn(python, ["-m", "uvicorn", "backend.api:app", "--host", "127.0.0.1",
  "--port", "18431", "--no-access-log"], { cwd: root, env, stdio: "inherit" });
let browser;

function runWorker() {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ["-m", "backend.worker", "--once"], { cwd: root, env, stdio: "inherit" });
    child.once("error", reject);
    child.once("exit", code => code === 0 ? resolve() : reject(new Error("Worker failed")));
  });
}

async function signIn(page) {
  await page.goto(origin);
  await page.getByLabel("Local access key").fill(key);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("heading", { name: "Video workspace" }).waitFor();
}

try {
  for (let attempt = 0; ; attempt++) {
    if (api.exitCode !== null || attempt === 40) throw new Error("API failed to start");
    if (await fetch(origin + "/health").then(response => response.ok).catch(() => false)) break;
    await wait(250);
  }
  browser = await chromium.launch({ channel: process.env.CP_BROWSER_CHANNEL || "chrome" });
  const first = await browser.newPage();
  await signIn(first);
  await first.getByLabel("Source video").setInputFiles({
    name: "synthetic.mp4", mimeType: "video/mp4", buffer: Buffer.from("Explicit browser mock fixture"),
  });
  await first.getByRole("button", { name: "Upload and queue" }).click();
  await first.getByRole("status").filter({ hasText: "queued" }).waitFor();
  await first.close();

  await runWorker();
  const second = await browser.newPage();
  await signIn(second);
  await second.getByRole("heading", { name: "Review private mock upload" }).waitFor();
  await second.getByLabel("Made for kids").selectOption("no");
  await second.getByLabel("Altered or synthetic content").selectOption("yes");
  await second.getByLabel("Notify subscribers").selectOption("no");
  await second.getByLabel("License").selectOption("youtube");
  await second.getByRole("button", { name: "Approve simulation" }).click();
  await second.getByRole("status").filter({ hasText: "approved" }).waitFor();
  await runWorker();
  await second.getByRole("status").filter({ hasText: "completed" }).waitFor();
  const leftover = (await readdir(data)).filter(name => !name.startsWith("jobs.sqlite3"));
  assert.deepEqual(leftover, []);
  console.log("Browser workflow passed with verified staging cleanup.");
} finally {
  await browser?.close();
  if (api.exitCode === null && api.signalCode === null) {
    const closed = new Promise(resolve => api.once("close", resolve));
    api.kill();
    await closed;
  }
  await rm(data, { recursive: true, force: true });
}
