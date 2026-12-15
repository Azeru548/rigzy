/** Render a contact sheet of key moments for a quick visual check. */
import { chromium } from "playwright";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const FILM_URL = process.env.FILM_URL || "http://127.0.0.1:4173/index.html";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.join(HERE, "preview");
const TIMES = [
  2.5, 6, 10, 14, 18, 23, 28.5, 32, 36, 40, 44, 52, 56, 60.5, 66.5, 73, 79, 85.8, 91, 96, 102, 110, 112, 120, 127, 134, 138, 142, 152, 160, 163,
];

await fs.rm(OUT, { recursive: true, force: true });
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
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
page.on("console", (message) => {
  if (message.type() === "error") console.log("[preview error]", message.text());
});
page.on("pageerror", (error) => console.log("[preview pageerror]", error.message));
await page.goto(FILM_URL, { waitUntil: "networkidle", timeout: 120000 });
await page.waitForFunction("window.__ready === true", { timeout: 120000 });

for (let i = 0; i < TIMES.length; i += 1) {
  const t = TIMES[i];
  await page.evaluate((time) => window.__setTime(time), t);
  await page.screenshot({
    path: path.join(OUT, `${String(i).padStart(2, "0")}.jpg`),
    type: "jpeg",
    quality: 90,
  });
  console.log("[preview]", i, t);
}
await browser.close();
