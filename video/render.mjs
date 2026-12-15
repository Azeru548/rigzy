/**
 * Render the film frame by frame in headless Chromium.
 *
 * The page exposes `window.__setTime(t)`, which seeks the GSAP timeline and
 * redraws the Three.js objects deterministically. Each frame is a JPEG.
 */
import { chromium } from "playwright";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const FILM_URL = process.env.FILM_URL || "http://127.0.0.1:4173/index.html";
const FPS = Number(process.env.FPS || 30);
const DURATION = Number(process.env.DURATION || 166);
const FROM = Number(process.env.FROM || 0);
const TO = Number(process.env.TO || DURATION);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.join(HERE, "frames");

await fs.mkdir(OUT, { recursive: true });

const browser = await chromium.launch({
  args: [
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "--ignore-gpu-blocklist",
    "--disable-gpu-sandbox",
  ],
});

const page = await browser.newPage({
  viewport: { width: 1920, height: 1080 },
  deviceScaleFactor: 1,
});
page.on("console", (message) => {
  if (message.type() === "error" || message.type() === "warning") {
    console.log(`[film ${message.type()}]`, message.text());
  }
});
page.on("pageerror", (error) => console.log("[film pageerror]", error.message));

await page.goto(FILM_URL, { waitUntil: "networkidle", timeout: 120000 });
await page.waitForFunction("window.__ready === true", { timeout: 120000 });
await page.waitForTimeout(300);

const total = Math.round((TO - FROM) * FPS);
console.log(`[render] ${total} frames from ${FROM}s to ${TO}s at ${FPS} fps`);

for (let i = 0; i < total; i += 1) {
  const t = FROM + i / FPS;
  await page.evaluate((time) => window.__setTime(time), t);
  const framePath = path.join(OUT, `${String(i).padStart(5, "0")}.jpg`);
  await page.screenshot({ path: framePath, type: "jpeg", quality: 92 });
  if (i % 150 === 0) {
    console.log(`[render] frame ${i}/${total} t=${t.toFixed(2)}s`);
  }
}

console.log("[render] done");
await browser.close();
