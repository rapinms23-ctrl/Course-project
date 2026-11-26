import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const BASE = process.env.APP_URL ?? "http://localhost:5173";
export const API = process.env.API_URL ?? "http://localhost:8000";
const here = path.dirname(fileURLToPath(import.meta.url));
export const CUBE = path.join(here, "cube.glb");
const SHOTS = path.join(here, "shots");
fs.mkdirSync(SHOTS, { recursive: true });

// CHROME_PATH (+ CHROME_ARGS) — свой браузер; иначе берётся Chrome, который ставит puppeteer
export async function launch() {
  const exe = process.env.CHROME_PATH;
  const puppeteer = (await import(exe ? "puppeteer-core" : "puppeteer")).default;
  return puppeteer.launch({
    executablePath: exe || undefined, headless: exe ? "shell" : true,
    args: ["--no-sandbox", "--window-size=1500,950", ...(process.env.CHROME_ARGS ? process.env.CHROME_ARGS.split(" ") : [])],
    defaultViewport: { width: 1500, height: 950 },
  });
}
export function watch(page, label, errors) {
  page.on("pageerror", (e) => errors.push(`[${label}] pageerror: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") errors.push(`[${label}] console: ${m.text()}`); });
  page.on("response", (r) => { if (r.status() >= 500) errors.push(`[${label}] HTTP ${r.status()} ${r.url()}`); });
}
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function clickText(page, sel, text) {
  const ok = await page.evaluate((sel, text) => {
    const el = [...document.querySelectorAll(sel)].find((e) => e.textContent.trim().includes(text));
    if (!el) return false; el.click(); return true;
  }, sel, text);
  if (!ok) throw new Error(`не нашёл ${sel} с текстом «${text}»`);
}
export async function shot(page, name, sel) {
  const file = path.join(SHOTS, `${name}.png`);
  const el = sel ? await page.$(sel) : null;
  await (el ?? page).screenshot({ path: file });
}

// ---- API: быстрая подготовка данных ----
export async function api(method, url, token, body) {
  const r = await fetch(API + "/api" + url, { method, headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  if (r.status === 204) return null;
  const j = await r.json();
  if (!r.ok) throw new Error(`${method} ${url}: ${r.status} ${JSON.stringify(j)}`);
  return j;
}
export async function regApi(name) {
  const email = `${name}${Date.now()}${Math.floor(Math.random() * 1000)}@t.io`;
  const j = await api("POST", "/auth/register", null, { email, name, password: "secret12" });
  return { token: j.access_token, id: j.user.id, email, role: j.user.role };
}
export async function uploadApi(token, taskId, assetId) {
  const fd = new FormData();
  fd.append("file", new Blob([fs.readFileSync(CUBE)]), "cube.glb");
  if (assetId) fd.append("asset_id", String(assetId));
  const r = await fetch(`${API}/api/tasks/${taskId}/assets`, { method: "POST", headers: { Authorization: "Bearer " + token }, body: fd });
  return r.json();
}

// ---- браузер ----
export async function openAs(browser, user, errors, label) {
  const ctx = await browser.createBrowserContext();
  const page = await ctx.newPage();
  watch(page, label, errors);
  await page.evaluateOnNewDocument((t) => localStorage.setItem("token", t), user.token);
  await page.goto(BASE, { waitUntil: "networkidle0" });
  await page.waitForSelector("aside");
  return page;
}
export async function openTask(page, title) {
  await page.evaluate((title) => { [...document.querySelectorAll(".card .title")].find((e) => e.textContent.includes(title)).click(); }, title);
  await page.waitForSelector(".panel");
  await sleep(400);
}
export async function dragCard(page, title, colTitle) {
  const from = await page.evaluateHandle((t) => [...document.querySelectorAll(".card")].find((c) => c.textContent.includes(t)), title);
  const to = await page.evaluateHandle((t) => [...document.querySelectorAll(".column")].find((c) => c.querySelector("h3").textContent.includes(t)), colTitle);
  const a = await from.boundingBox(), b = await to.boundingBox();
  await page.mouse.move(a.x + 20, a.y + 15);
  await page.mouse.down();
  await page.mouse.move(a.x + 40, a.y + 30, { steps: 4 });
  await page.mouse.move(b.x + b.width / 2, b.y + 80, { steps: 25 });
  await sleep(250);
  await page.mouse.up();
  await sleep(700);
}
