/**
 * Capture the real, deployed Rigzy app for the demo video.
 *
 * Every screenshot in the film comes from this script. Nothing is mocked and no
 * number is drawn into a screenshot: the app itself renders the values.
 */
import { chromium } from "playwright";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const BASE = (process.env.RIGZY_URL || "https://rigzy.vercel.app").replace(/\/$/, "");
const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.join(HERE, "assets");
await fs.mkdir(OUT, { recursive: true });

const BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263";
const BROK = "2eqFvLZTCUNxNPSKVdcpjFPuudvP44fHSQVJHyVgETCH";
// A valid base58 mint the provider does not know. Resolve returns `no_pools`, so
// the app shows its honest "has not observed this mint" page.
const UNKNOWN = "B7kQm2xR9pL4nT6vWyZ8cF5hJ3sD9gA2eU4wM6qN8rK3";

const capture = {
  base: BASE,
  desktop: {},
  mobile: {},
  capturedAt: new Date().toISOString(),
};

const log = (...args) => console.log("[capture]", ...args);

async function shot(page, name, options = {}) {
  await page.screenshot({
    path: path.join(OUT, name),
    type: "jpeg",
    quality: 95,
    ...options,
  });
  log("saved", name);
}

async function safe(name, fn) {
  try {
    await fn();
  } catch (error) {
    log("skipped", name, "-", String(error?.message || error).split("\n")[0]);
  }
}

const browser = await chromium.launch();

/* ------------------------------------------------------------------ */
/* Desktop: home page, focus state, typed state, preview               */
/* ------------------------------------------------------------------ */
await safe("desktop home", async () => {
  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();
  await page.goto(`${BASE}/`, { waitUntil: "networkidle", timeout: 90000 });
  await page.waitForSelector("input#mint", { timeout: 30000 });
  await page.waitForTimeout(1200);
  await shot(page, "home-hero.jpg");

  const boxes = await page.evaluate(() => {
    const box = (node) => {
      if (!node) return null;
      const r = node.getBoundingClientRect();
      return {
        x: r.x,
        y: r.y,
        width: r.width,
        height: r.height,
        cx: r.x + r.width / 2,
        cy: r.y + r.height / 2,
        right: r.right,
        bottom: r.bottom,
      };
    };
    const input = document.querySelector("input#mint");
    const buttons = [...document.querySelectorAll('button[type="submit"]')];
    const button = buttons.find((b) => /analyse/i.test(b.textContent || "")) || buttons[0];
    const form = input?.closest("form") || null;
    const paragraphs = form ? [...form.querySelectorAll("p")] : [];
    const help = paragraphs.find((p) => /mint is the identity/i.test(p.textContent || "")) || paragraphs[0] || null;
    const aside = document.querySelector('aside[aria-label*="preview" i]') || document.querySelector("aside");
    const previewGrid = aside ? aside.querySelector("div div div") : null;
    return {
      viewport: { width: innerWidth, height: innerHeight },
      input: box(input),
      button: box(button),
      help: box(help),
      aside: box(aside),
      previewGrid: box(previewGrid),
    };
  });
  capture.desktop.home = boxes;
  log("home boxes", JSON.stringify(boxes));

  const inputLocator = page.locator("input#mint").first();
  await inputLocator.click();
  await page.waitForTimeout(350);
  await shot(page, "home-focused.jpg");
  capture.desktop.home.inputFocused = await page.evaluate(() => {
    const node = document.querySelector("input#mint");
    if (!node) return null;
    const r = node.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height };
  });

  await inputLocator.fill(BONK);
  await page.waitForTimeout(350);
  await shot(page, "home-typed.jpg");

  const preview = page.locator("aside").first();
  await safe("desktop preview", async () => {
    await preview.scrollIntoViewIfNeeded();
    await preview.screenshot({ path: path.join(OUT, "preview-desktop.jpg"), type: "jpeg", quality: 95 });
    log("saved preview-desktop.jpg");
    const label = preview.getByText("Price change, 1 hour", { exact: false }).first();
    const meta = preview.getByText("the series is empty", { exact: false }).first();
    await label.scrollIntoViewIfNeeded();
    await page.waitForTimeout(150);
    const pb = await preview.boundingBox();
    const lb = await label.boundingBox();
    const mb = await meta.boundingBox();
    if (pb && lb && mb) {
      const clip = {
        x: Math.max(0, lb.x - 22),
        y: Math.max(0, lb.y - 24),
        width: Math.min(1920 - Math.max(0, lb.x - 22), pb.x + pb.width - lb.x + 44),
        height: Math.min(1080 - Math.max(0, lb.y - 24), mb.y + mb.height + 26 - (lb.y - 24)),
      };
      await shot(page, "preview-unavailable.jpg", { clip });
      capture.desktop.unavailable = {
        preview: pb,
        label: lb,
        meta: mb,
        clip,
      };
    }
  });

  await context.close();
});

/* ------------------------------------------------------------------ */
/* Mobile: home page and the real preview tiles                         */
/* ------------------------------------------------------------------ */
await safe("mobile home", async () => {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  await page.goto(`${BASE}/`, { waitUntil: "networkidle", timeout: 90000 });
  await page.waitForSelector("input#mint", { timeout: 30000 });
  await page.waitForTimeout(900);
  await shot(page, "home-mobile.jpg");

  const preview = page.locator("aside").first();
  await page.addStyleTag({ content: "header { position: static !important; }" });
  await preview.scrollIntoViewIfNeeded();
  await page.waitForTimeout(200);
  await preview.screenshot({ path: path.join(OUT, "preview-mobile.jpg"), type: "jpeg", quality: 95 });
  log("saved preview-mobile.jpg");

  const label = preview.getByText("Price change, 1 hour", { exact: false }).first();
  const meta = preview.getByText("the series is empty", { exact: false }).first();
  await label.scrollIntoViewIfNeeded();
  await page.waitForTimeout(200);
  const pb = await preview.boundingBox();
  const lb = await label.boundingBox();
  const mb = await meta.boundingBox();
  if (pb && lb && mb) {
    const tileTop = lb.y - 20;
    const tileBottom = mb.y + mb.height + 22;
    const clip = {
      x: pb.x + 14,
      y: tileTop,
      width: pb.width - 28,
      height: tileBottom - tileTop,
    };
    await shot(page, "unavailable-mobile.jpg", { clip });
    capture.mobile.preview = {
      x: pb.x,
      y: pb.y,
      width: pb.width,
      height: pb.height,
      tileTopRatio: (tileTop - pb.y) / pb.height,
      tileCenterRatio: ((tileTop + tileBottom) / 2 - pb.y) / pb.height,
      tileHeightRatio: (tileBottom - tileTop) / pb.height,
    };
    log("mobile preview", JSON.stringify(capture.mobile.preview));
  }
  await context.close();
});

/* ------------------------------------------------------------------ */
/* Token pages: BONK, BROK, and an unknown mint                         */
/* ------------------------------------------------------------------ */
async function openTokenPage(page, mint, readyText) {
  await page.goto(`${BASE}/token/${mint}`, { waitUntil: "networkidle", timeout: 120000 });
  await page.getByText(readyText, { exact: false }).first().waitFor({ timeout: 60000 }).catch(() => {});
  await page.addStyleTag({ content: "header { position: static !important; }" });
  await page.waitForTimeout(900);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(300);
}

await safe("token pages", async () => {
  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();

  await safe("BONK", async () => {
    await openTokenPage(page, BONK, "Launch overview");
    await shot(page, "bonk-top.jpg");

    const overview = page.locator('section[aria-labelledby="overview"]').first();
    await safe("bonk overview", async () => {
      await overview.screenshot({ path: path.join(OUT, "bonk-overview.jpg"), type: "jpeg", quality: 95 });
      log("saved bonk-overview.jpg");
    });
    await safe("bonk findings", async () => {
      const findings = overview.locator("ol").first();
      await findings.scrollIntoViewIfNeeded();
      await page.waitForTimeout(200);
      await findings.screenshot({ path: path.join(OUT, "bonk-findings.jpg"), type: "jpeg", quality: 95 });
      log("saved bonk-findings.jpg");
    });
    await safe("bonk unavailable", async () => {
      const unavailable = page.locator("#unavailable").first();
      await unavailable.scrollIntoViewIfNeeded();
      await page.waitForTimeout(200);
      await unavailable.screenshot({ path: path.join(OUT, "bonk-unavailable.jpg"), type: "jpeg", quality: 95 });
      log("saved bonk-unavailable.jpg");
    });
    await safe("bonk cohort", async () => {
      const cohort = page.locator('section[aria-labelledby="cohort"]').first();
      await cohort.scrollIntoViewIfNeeded();
      await page.waitForTimeout(200);
      await cohort.screenshot({ path: path.join(OUT, "bonk-cohort.jpg"), type: "jpeg", quality: 95 });
      log("saved bonk-cohort.jpg");
    });
  });

  await safe("BROK", async () => {
    await openTokenPage(page, BROK, "Launch overview");
    await shot(page, "brok-top.jpg");
    const cohort = page.locator('section[aria-labelledby="cohort"]').first();
    await cohort.scrollIntoViewIfNeeded();
    await page.waitForTimeout(200);
    await cohort.screenshot({ path: path.join(OUT, "brok-cohort.jpg"), type: "jpeg", quality: 95 });
    log("saved brok-cohort.jpg");
  });

  await safe("unknown mint", async () => {
    await page.goto(`${BASE}/token/${UNKNOWN}`, { waitUntil: "networkidle", timeout: 120000 });
    await page
      .getByText(/has not observed this mint|On-demand discovery did not complete/i)
      .first()
      .waitFor({ timeout: 30000 })
      .catch(() => {});
    await page.addStyleTag({ content: "header { position: static !important; }" });
    await page.waitForTimeout(400);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(200);
    await shot(page, "not-observed.jpg");
  });

  await context.close();
});

/* ------------------------------------------------------------------ */
/* The real loading state: throttle the document so loading.tsx paints    */
/* ------------------------------------------------------------------ */
await safe("loading state", async () => {
  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 260,
    downloadThroughput: 85000,
    uploadThroughput: 85000,
  });
  await page.goto(`${BASE}/token/${BONK}`, { waitUntil: "commit", timeout: 90000 });
  await page.waitForTimeout(1100);
  await shot(page, "loading.jpg");
  await context.close();
});

await browser.close();
await fs.writeFile(path.join(OUT, "capture.json"), JSON.stringify(capture, null, 2));
log("done", JSON.stringify(capture.mobile), "capturedAt", capture.capturedAt);
