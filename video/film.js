/**
 * Rigzy — "Which one is the launch?" — the 2:46 demo film.
 *
 * Every number and screenshot in this film comes from the live Rigzy API and the
 * live rigzy.vercel.app deploy (captured by capture.mjs). The film is silent:
 * narration and music are added separately.
 */
import * as THREE from "three";
import { gsap } from "gsap";

const W = 1920;
const H = 1080;
const DURATION = 166;
const BPM = 120;
const BEAT = 60 / BPM;
const EIGHTH = BEAT / 2;
const SIXTEENTH = BEAT / 4;

const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const lerp = (a, b, p) => a + (b - a) * p;
const easeOutCubic = (p) => 1 - Math.pow(1 - p, 3);
const easeInCubic = (p) => p * p * p;
const easeInOutCubic = (p) => (p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2);
const smooth = (p) => p * p * (3 - 2 * p);
const easeOutBack = (p) => {
  const c1 = 1.70158;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(p - 1, 3) + c1 * Math.pow(p - 1, 2);
};

const wx = (x) => x - W / 2;
const wy = (y) => H / 2 - y;
const shortMint = (mint) => `${mint.slice(0, 4)}…${mint.slice(-4)}`;

const BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263";
const BONK_SHORT = "DezXAZ…pPB263";

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "style") Object.assign(node.style, value);
    else if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2).toLowerCase(), value);
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const q = (selector) => document.querySelector(selector);
const qa = (selector) => [...document.querySelectorAll(selector)];

const uiBack = q("#uiBack");
const ui = q("#ui");
const canvas = q("#gl");

let poppyMints = [];
try {
  poppyMints = await (await fetch("./poppy-mints.json", { cache: "no-store" })).json();
} catch {
  poppyMints = [];
}
if (!Array.isArray(poppyMints) || poppyMints.length < 12) {
  poppyMints = ["POPPY", "POPPY", "POPPY", "POPPY", "POPPY", "POPPY", "POPPY", "POPPY", "POPPY", "POPPY", "POPPY", "POPPY"];
}

let bounds = null;
try {
  bounds = await (await fetch("./assets/capture.json", { cache: "no-store" })).json();
} catch {
  bounds = null;
}

const inputPx = bounds?.desktop?.home?.input || { x: 394, y: 612, width: 336, height: 48 };
const buttonPx = bounds?.desktop?.home?.button || { x: 740, y: 612, width: 165, height: 48 };
const helpPx = bounds?.desktop?.home?.help || { x: 394, y: 674, width: 420, height: 18 };
const previewMeta = bounds?.mobile?.preview || null;

/* ------------------------------------------------------------------ */
/* Three.js scene                                                      */
/* ------------------------------------------------------------------ */
const renderer = new THREE.WebGLRenderer({
  canvas,
  antialias: true,
  alpha: true,
  preserveDrawingBuffer: true,
});
renderer.setPixelRatio(1);
renderer.setSize(W, H, false);
renderer.setClearColor(0x000000, 0);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(45, W / H, 10, 10000);
const CAM_Z = H / 2 / Math.tan(THREE.MathUtils.degToRad(22.5));
camera.position.set(0, 0, CAM_Z);
camera.lookAt(0, 0, 0);
camera.updateMatrixWorld(true);

scene.add(new THREE.AmbientLight(0xffffff, 1.5));
const keyLight = new THREE.DirectionalLight(0xffffff, 2.6);
keyLight.position.set(-700, 900, 1200);
scene.add(keyLight);
const rimLight = new THREE.DirectionalLight(0xbfe8ff, 0.8);
rimLight.position.set(900, -500, 700);
scene.add(rimLight);

const dummy = new THREE.Object3D();
const tmpVector = new THREE.Vector3();
const tmpColor = new THREE.Color();

/* ------------------------------------------------------------------ */
/* Build the DOM                                                       */
/* ------------------------------------------------------------------ */
const floaters = [];
const addFloater = (el, amp = 6, phase = 0, speed = 1) => {
  floaters.push({ el, amp, phase, speed });
};

/* 1a — the copycats */
const g1aBack = h(
  "div",
  { id: "g1aBack", class: "scene" },
  h("img", { id: "homeDim", src: "assets/home-hero.jpg", alt: "" }),
  h("div", { id: "g1aVeil" })
);
uiBack.append(g1aBack);

const g1a = h("div", { id: "g1a", class: "scene" });
ui.append(g1a);

const poppyLayout = [
  { x: 742, y: 236, size: 190, ry: -10, rx: 4, rz: -2, color: "var(--lime)" },
  { x: 1216, y: 106, size: 92, ry: -18, rx: 8, rz: 4, color: "var(--ink)" },
  { x: 1440, y: 200, size: 78, ry: -22, rx: 4, rz: -3, color: "var(--muted)" },
  { x: 1584, y: 342, size: 70, ry: -16, rx: 6, rz: 5, color: "var(--ink)" },
  { x: 1620, y: 536, size: 88, ry: -24, rx: 3, rz: -4, color: "var(--lime)" },
  { x: 1444, y: 726, size: 86, ry: -14, rx: 7, rz: 3, color: "var(--muted)" },
  { x: 1190, y: 846, size: 80, ry: -18, rx: 5, rz: -5, color: "var(--ink)" },
  { x: 904, y: 884, size: 72, ry: -22, rx: 4, rz: 4, color: "var(--lime)" },
  { x: 606, y: 826, size: 88, ry: -12, rx: 6, rz: -3, color: "var(--ink)" },
  { x: 376, y: 664, size: 80, ry: -20, rx: 5, rz: 3, color: "var(--muted)" },
  { x: 246, y: 468, size: 86, ry: -16, rx: 4, rz: -4, color: "var(--ink)" },
  { x: 292, y: 250, size: 72, ry: -22, rx: 7, rz: 4, color: "var(--lime)" },
];
const poppy = poppyLayout.map((p, i) => {
  const text = h("div", {
    class: "poppyText",
    style: {
      fontSize: `${p.size}px`,
      color: p.color,
      transform: `perspective(1100px) rotateY(${p.ry}deg) rotateX(${p.rx}deg) rotateZ(${p.rz}deg)`,
    },
    text: "POPPY",
  });
  const tag = h("div", {
    class: "mintTag",
    style: { fontSize: `${Math.max(11, Math.round(p.size * 0.14))}px` },
    text: shortMint(poppyMints[i % poppyMints.length]),
  });
  const item = h("div", { class: "poppyItem", style: { left: `${p.x}px`, top: `${p.y}px` } }, text, tag);
  g1a.append(item);
  return { item, text, tag };
});
poppy.forEach((p, i) => addFloater(p.item, 5 + (i % 4) * 2, i * 1.3, 0.85 + (i % 3) * 0.18));

/* 1b — twelve mints, one name */
const g1bText = h(
  "div",
  { id: "g1bText", class: "scene" },
  h("div", { class: "g1bLine", id: "g1bL1", style: { color: "var(--ink)" }, text: "12 mints." }),
  h("div", { class: "g1bLine", id: "g1bL2", style: { color: "var(--lime)" }, text: "1 name." }),
  h("div", { class: "g1bLine", id: "g1bL3", style: { color: "var(--salmon)" }, text: "0.00 days old." })
);
ui.append(g1bText);

/* 1c — coins pour into the phone */
const phone1 = h(
  "div",
  { id: "phone1" },
  h("img", { id: "phone1Img", src: "assets/home-mobile.jpg", alt: "" }),
  h("div", { class: "phoneNotch" })
);
const g1cBack = h("div", { id: "g1cBack", class: "scene" }, phone1);
uiBack.append(g1cBack);
const g1cText = h("div", { id: "g1cText", class: "scene" }, h("div", { id: "g1cCaption", text: "rigzy.vercel.app" }));
ui.append(g1cText);

/* 2a — who it is for */
const g2a = h(
  "div",
  { id: "g2a", class: "scene" },
  h(
    "div",
    { id: "g2aText" },
    h("div", { class: "audienceLine", id: "aud1", style: { color: "var(--ink)" }, text: "Solana trader." }),
    h("div", { class: "audienceLine", id: "aud2", style: { color: "var(--muted)" }, text: "Researcher." })
  ),
  h("div", { id: "timerNum", text: "30s" })
);
ui.append(g2a);

/* 2b — the magnifier */
const card1 = h(
  "div",
  { class: "magCard", id: "cardName", style: { left: "1040px", top: "214px", width: "430px", height: "236px" } },
  h("div", { class: "cardLabel", text: "A NAME" }),
  h("div", { class: "cardBig", text: "POPPY" }),
  h(
    "svg",
    { class: "slash", viewBox: "0 0 430 236" },
    h("line", { x1: 26, y1: 26, x2: 404, y2: 210, "stroke-dasharray": "480", "stroke-dashoffset": "480" }),
    h("line", { x1: 404, y1: 26, x2: 26, y2: 210, "stroke-dasharray": "480", "stroke-dashoffset": "480" })
  )
);
const card2 = h(
  "div",
  { class: "magCard", id: "cardChart", style: { left: "1160px", top: "512px", width: "472px", height: "246px" } },
  h("div", { class: "cardLabel", text: "A PRICE CHART" }),
  h(
    "svg",
    { class: "slash", viewBox: "0 0 472 246", style: { opacity: 0.75 } },
    h("polyline", {
      points: "34,188 108,166 178,180 248,124 318,152 380,86 438,62",
      fill: "none",
      stroke: "var(--lime)",
      "stroke-width": 7,
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
    })
  ),
  h(
    "svg",
    { class: "slash", viewBox: "0 0 472 246" },
    h("line", { x1: 26, y1: 26, x2: 446, y2: 220, "stroke-dasharray": "520", "stroke-dashoffset": "520" }),
    h("line", { x1: 446, y1: 26, x2: 26, y2: 220, "stroke-dasharray": "520", "stroke-dashoffset": "520" })
  )
);
const g2bBack = h("div", { id: "g2bBack", class: "scene" }, card1, card2);
uiBack.append(g2bBack);

const g2bText = h(
  "div",
  { id: "g2bText", class: "scene" },
  h("div", { class: "g2bTitle", text: "Is this" }),
  h("div", { class: "g2bTitle", text: "launch" }),
  h("div", { class: "g2bTitle", id: "g2bReal", style: { color: "var(--lime)" }, text: "real?" })
);
ui.append(g2bText);
addFloater(card1, 7, 0.4, 0.75);
addFloater(card2, 9, 2.1, 0.68);

/* 2c — the mint is the identity */
const g2c = h("div", { id: "g2c", class: "scene" });
g2c.append(
  h("div", { id: "homePlane2c" }, h("img", { id: "homePlane2cImg", src: "assets/home-hero.jpg", alt: "" })),
  h(
    "div",
    { id: "mintIdentity" },
    h("div", { class: "mintLineA", text: "The mint is" }),
    h("div", { class: "mintLineB", text: "the identity." })
  ),
  h("div", { id: "mintUnderline" })
);
ui.append(g2c);

/* 3 — the live lookup */
const lookupShot = h("img", { id: "lookupShot", src: "assets/home-hero.jpg", alt: "" });
const lookupShotFocus = h("img", { id: "lookupShotFocus", src: "assets/home-focused.jpg", alt: "" });
const charW = (() => {
  const probe = h("span", {
    style: {
      position: "absolute",
      visibility: "hidden",
      fontFamily: "var(--mono)",
      fontSize: "15px",
      whiteSpace: "pre",
    },
    text: "M".repeat(44),
  });
  document.body.append(probe);
  const width = probe.getBoundingClientRect().width / 44;
  probe.remove();
  return width || 9;
})();
const typedChars = [...BONK].map((ch) =>
  h("span", { class: "char", style: { width: `${charW}px` }, text: ch })
);
const typedText = h("div", { id: "typedText" }, typedChars);
const fieldOverlay = h(
  "div",
  {
    id: "fieldOverlay",
    style: {
      left: `${inputPx.x + 2}px`,
      top: `${inputPx.y + 2}px`,
      width: `${inputPx.width - 4}px`,
      height: `${inputPx.height - 4}px`,
    },
  },
  typedText
);
const keyBars = Array.from({ length: 44 }, () => h("div", { class: "keyBar" }));
const keyStrip = h(
  "div",
  {
    id: "keyStrip",
    style: {
      left: `${inputPx.x + 16}px`,
      top: `${inputPx.y + inputPx.height + 6}px`,
      width: `${inputPx.width - 32}px`,
    },
  },
  ...keyBars
);
const btnHotspot = h("div", {
  id: "btnHotspot",
  style: {
    left: `${buttonPx.x}px`,
    top: `${buttonPx.y}px`,
    width: `${buttonPx.width}px`,
    height: `${buttonPx.height}px`,
  },
});
const lookupZoom = h("div", { id: "lookupZoom" }, lookupShot, lookupShotFocus, fieldOverlay, keyStrip, btnHotspot);
const lookupTilt = h("div", { id: "lookupTilt" }, lookupZoom);
const fieldClick = h("div", { class: "clickRing", id: "fieldClick" });
const rippleRings = [0, 1, 2].map(() => h("div", { class: "rippleRing" }));
const buttonFlash = h("div", { id: "buttonFlash" });
const trailDots = Array.from({ length: 14 }, () => h("div", { class: "trailDot" }));
const cursorDot = h("div", { id: "cursorDot" });
const cursor = h("div", { id: "cursor" }, cursorDot);
const ghosts = [...BONK].map((ch) =>
  h("span", { class: "ghost", text: ch })
);
const g3 = h(
  "div",
  { id: "g3", class: "scene" },
  lookupTilt,
  ...ghosts,
  ...trailDots,
  fieldClick,
  ...rippleRings,
  buttonFlash,
  cursor
);
ui.append(g3);

/* 3d — loading launch */
const loadingShot = h("img", { id: "loadingShot", src: "assets/loading.jpg", alt: "" });
const loadingFallback = h(
  "div",
  { id: "loadingFallback" },
  h("div", { class: "loadingTitle", text: "Loading launch…" }),
  h("div", {
    class: "loadingCopy",
    text: "If Rigzy has not seen this mint before, it asks the data provider for the launch pools, selects the canonical pool, and collects the available candles. That first lookup can take a few seconds. Nothing is estimated while it runs.",
  }),
  h("div", { class: "loadingMint", text: BONK })
);
const g3dBack = h("div", { id: "g3dBack", class: "scene" }, loadingShot, loadingFallback);
uiBack.append(g3dBack);
const loadingScan = h("div", { id: "loadingScan" });
const loadingResolve = h("div", { id: "loadingResolve", text: "resolving pools…" });
const loadingGyroHint = h("div", { id: "loadingGyroHint", text: "ON-DEMAND LOOKUP" });
const g3d = h("div", { id: "g3d", class: "scene" }, loadingScan, loadingResolve, loadingGyroHint);
ui.append(g3d);

/* 3e — report fields burst out as 3D cards */
const reportPlane = h(
  "div",
  { id: "reportPlane" },
  h("img", { id: "reportPlaneImg", src: "assets/bonk-top.jpg", alt: "" })
);
const g3eBack = h("div", { id: "g3eBack", class: "scene" }, reportPlane);
uiBack.append(g3eBack);

const factData = [
  { id: "fPools", label: "Known pools", value: "398", x: 396, y: 176, w: 380, lime: true },
  { id: "fLaunch", label: "Launched", value: "2023-01-05 08:16 UTC", x: 830, y: 128, w: 520, lime: false },
  { id: "fDex", label: "DEX", value: "raydium", x: 1392, y: 188, w: 370, lime: false },
  { id: "fQuote", label: "Quote asset", value: "STABLE (USDC)", x: 604, y: 566, w: 500, lime: false },
  { id: "fAge", label: "Age", value: "1440d 11h", x: 1148, y: 604, w: 410, lime: true },
];
const factCards = factData.map((fact) =>
  h(
    "div",
    {
      class: "factCard",
      id: fact.id,
      style: { left: `${fact.x}px`, top: `${fact.y}px`, width: `${fact.w}px`, height: "132px" },
    },
    h("div", { class: "factLabel", text: fact.label }),
    h("div", { class: `factValue${fact.lime ? " lime" : ""}`, text: fact.value })
  )
);
const pillData = [
  { label: "observing", dot: "", x: 520 },
  { label: "confidence medium", dot: "amber", x: 786 },
  { label: "incomplete history", dot: "salmon", x: 1148 },
];
const pills = pillData.map((p) =>
  h(
    "div",
    { class: "pill", style: { left: `${p.x}px`, top: "62px" } },
    h("span", { class: `pillDot ${p.dot}`.trim() }),
    h("span", { text: p.label })
  )
);
const credit3e = h(
  "div",
  { id: "credit3e" },
  "Powered by ",
  h("b", { text: "CoinGecko" }),
  " API"
);
const g3e = h("div", { id: "g3e", class: "scene" }, ...factCards, ...pills, credit3e);
ui.append(g3e);

/* 3f — 1 of 398 survives */
const g3f = h(
  "div",
  { id: "g3f", class: "scene" },
  h(
    "div",
    { id: "orbitCount" },
    h("span", { class: "orbitOne", text: "1" }),
    h("span", { class: "orbitTotal", text: "/398" })
  ),
  h("div", { class: "orbitMeta", text: "CANONICAL LAUNCH POOL" }),
  h("div", { class: "orbitMetaMuted", text: "raydium · USDC (STABLE)" }),
  h("div", { class: "orbitMetaMuted", text: "2023-01-05 08:16 UTC" })
);
ui.append(g3f);
const pushNode = h("div", { id: "pushNode" });
ui.append(pushNode);

/* 4a — measured, not assumed */
const g4a = h(
  "div",
  { id: "g4a", class: "scene" },
  h(
    "div",
    { id: "g4aText" },
    h("div", { class: "bigMetric", id: "bigDecay", text: "0.16×" }),
    h("div", { class: "metricCaption", id: "decayCaption", text: "DAY 7 VOLUME ÷ DAY 1" }),
    h(
      "div",
      { class: "computedChip", id: "decayChip" },
      h("span", { class: "dot" }),
      "computed"
    )
  ),
  h("div", { class: "barLabel", id: "barLabel1", style: { left: "1170px", top: "936px", width: "240px" } }, "D1 ", h("small", { text: "$991.8K" })),
  h("div", { class: "barLabel", id: "barLabel7", style: { left: "1400px", top: "936px", width: "240px" } }, "D7 ", h("small", { text: "$162.9K" }))
);
ui.append(g4a);

/* 4b — the drawdown ribbon */
const g4b = h(
  "div",
  { id: "g4b", class: "scene" },
  h(
    "div",
    { class: "ribbonLabel peak", id: "peakLabel" },
    "PEAK 09:00 UTC",
    h("small", { text: "peak $0.00000435" })
  ),
  h(
    "div",
    { class: "ribbonLabel trough", id: "troughLabel" },
    "TROUGH DAY 7",
    h("small", { text: "trough $0.00000087" })
  ),
  h("div", { id: "dropBig", text: "−80.0%" })
);
ui.append(g4b);

/* 4c — time to peak */
const g4c = h(
  "div",
  { id: "g4c", class: "scene" },
  h("div", { id: "clock43", text: "43m" }),
  h("div", { id: "clockMeta", text: "TIME TO THE HIGHEST CLOSE" }),
  h(
    "div",
    { id: "tileWindow" },
    h("img", { id: "tileScroll", src: "assets/preview-mobile.jpg", alt: "" }),
    h(
      "div",
      { id: "tileFallback" },
      h(
        "div",
        { class: "fallbackHead" },
        h("span", { text: "Price change, 1 hour" }),
        h("span", { class: "status" }, h("i"), " unavailable")
      ),
      h("div", { class: "fallbackValue", text: "API coverage missing" }),
      h("div", { class: "fallbackNote", text: "the series is empty" })
    )
  ),
  h("div", { id: "tileWindowCaption", text: "home preview · live tiles" })
);
ui.append(g4c);

/* 5a — the honest gap */
const tile5aFallback = h(
  "div",
  { id: "tile5aFallback" },
  h(
    "div",
    { class: "fallbackHead" },
    h("span", { text: "Price change, 1 hour" }),
    h("span", { class: "status" }, h("i"), " unavailable")
  ),
  h("div", { class: "fallbackValue", text: "API coverage missing" }),
  h("div", { class: "fallbackNote", text: "the series is empty" })
);
const g5a = h(
  "div",
  { id: "g5a", class: "scene" },
  h(
    "div",
    { id: "tile5aWrap" },
    h("img", { id: "tile5aImg", src: "assets/unavailable-mobile.jpg", alt: "" }),
    tile5aFallback
  )
);
ui.append(g5a);

/* 5b — 0% is not a value */
const g5b = h(
  "div",
  { id: "g5b", class: "scene" },
  h("div", { id: "zero5b", text: "0%" }),
  h("div", { id: "zeroStrike" })
);
ui.append(g5b);

/* 5c — missing is not zero */
const g5c = h(
  "div",
  { id: "g5c", class: "scene" },
  h(
    "div",
    { id: "g5cText" },
    h("div", { class: "missingLine", id: "miss1", text: "Missing" }),
    h("div", { class: "missingLine", id: "miss2" }, "is not"),
    h("div", { class: "missingLine", id: "miss3" }, h("span", { class: "zero", text: "zero." }))
  ),
  h("div", { id: "reasonCallout" }),
  h(
    "div",
    { id: "reasonTag" },
    h("span", { class: "rlabel", text: "reason" }),
    "series empty"
  ),
  h("div", { id: "g5cSmall", text: "status: API coverage missing" })
);
ui.append(g5c);

/* 6a / 6b — every launch, filters */
const g6a = h(
  "div",
  { id: "g6a", class: "scene" },
  h("div", { id: "g6aTitle", text: "Every launch" }),
  h("div", { id: "g6aSub", text: "all ages · all DEXes" })
);
ui.append(g6a);
const chipData = ["same age", "same DEX", "same quote"];
const chips = chipData.map((label) =>
  h("div", { class: "filterChip" }, h("span", { class: "check", text: "✓" }), h("span", { text: label }))
);
const g6b = h(
  "div",
  { id: "g6b", class: "scene" },
  h("div", { id: "g6bChips" }, ...chips),
  h(
    "div",
    { id: "g6bCount" },
    h("b", { text: "8" }),
    " measured of 48 launches · level MONTH"
  )
);
ui.append(g6b);

/* 6c — below twenty peers, no percentile */
const g6c = h("div", { id: "g6c", class: "scene" });
const cohortSlots = Array.from({ length: 20 }, (_, i) => h("div", { class: `slot${i < 8 ? " filled" : ""}` }));
const slotMarker = h("div", { id: "slotMarker" });
const cohortPanelFallback = h(
  "div",
  { id: "cohortPanelFallback" },
  h("h3", { text: "Historical cohort comparison" }),
  h("p", {
    text: "This token against comparable launches at the same age. A percentile is published only when at least 20 comparable launches have a measured value.",
  }),
  h("div", {
    class: "reason",
    text: "Measured, but waiting for a 20-peer sample. 8 of 20 measured peers needed · 48 launches in the matched group · level MONTH.",
  })
);
g6c.append(
  h(
    "div",
    { id: "g6cText" },
    h("div", { class: "g6cLine", id: "g6cLine1" }, "< 20 peers →"),
    h("div", { class: "g6cLine", id: "g6cLine2" }, h("span", { class: "salmon", text: "no percentile." })),
    h("div", {
      class: "g6cSub",
      id: "g6cSub",
      text: "The percentile comes with its peer count and the level used. Below twenty peers, no percentile is published.",
    })
  ),
  h("div", { id: "cohortSlots" }, ...cohortSlots),
  slotMarker,
  h("div", { id: "slotLabel" }, h("b", { text: "8 of 20" }), " measured peers · 48 launches · level MONTH"),
  h(
    "div",
    { id: "cohortPanelWrap" },
    h("img", { id: "cohortPanelImg", src: "assets/brok-cohort.jpg", alt: "" }),
    cohortPanelFallback
  )
);
ui.append(g6c);

/* 7a — pipeline */
const g7a = h(
  "div",
  { id: "g7a", class: "scene" },
  h("div", { id: "g7aTitle", text: "THE PIPELINE" }),
  h("div", { class: "pipeLabel api", id: "pipeApi", style: { left: "150px", top: "404px" }, text: "CoinGecko API" }),
  h("div", { class: "pipeLabel", id: "pipeDiscover", style: { left: "548px", top: "440px" }, text: "discover" }),
  h("div", { class: "pipeLabel", id: "pipeResolve", style: { left: "820px", top: "440px" }, text: "resolve" }),
  h("div", { class: "pipeLabel", id: "pipeObserve", style: { left: "1080px", top: "440px" }, text: "observe" }),
  h("div", { class: "pipeLabel", id: "pipeCohort", style: { left: "1330px", top: "440px" }, text: "cohort" }),
  h("div", { class: "pipeSub", id: "pipeSub", text: "network: solana" })
);
ui.append(g7a);

/* 7b — slabs, wires, discover/resolve/observe */
const slabData = [
  { id: "sNew", label: "new_pools", x: 120, y: 150, tag: "discover" },
  { id: "sTrend", label: "trending_pools", x: 154, y: 254, tag: "discover" },
  { id: "sMega", label: "megafilter", x: 188, y: 358, tag: "discover" },
  { id: "sTok", label: "token_pools", x: 222, y: 462, tag: "resolve", hot: true },
  { id: "sOhlcv", label: "pool_ohlcv", x: 256, y: 566, tag: "observe" },
];
const slabEls = slabData.map((slab) =>
  h(
    "div",
    {
      class: `slab${slab.hot ? " hot" : ""}`,
      id: slab.id,
      style: {
        left: `${slab.x}px`,
        top: `${slab.y}px`,
        width: "560px",
      },
    },
    h("span", { text: slab.label }),
    h("span", { class: "slabTag", text: slab.tag })
  )
);
const wireSvg = h(
  "svg",
  { id: "g7bWires", viewBox: "0 0 1920 1080" },
  ...slabData.map((slab) =>
    h("path", {
      d: `M ${slab.x + 560} ${slab.y + 44} C ${slab.x + 700} ${slab.y + 44}, 860 500, 1020 500`,
      "path-length": "1",
      "stroke-dasharray": "1",
      "stroke-dashoffset": "1",
    })
  ),
  h("circle", { cx: 900, cy: 500, r: 8, id: "wireHub", style: { opacity: 0 } })
);
const g7b = h(
  "div",
  { id: "g7b", class: "scene" },
  ...slabEls,
  wireSvg,
  h(
    "div",
    { id: "g7bText" },
    h("div", { class: "stageLine", id: "stage1", text: "Discover." }),
    h("div", { class: "stageLine", id: "stage2", text: "Resolve." }),
    h("div", { class: "stageLine obs", id: "stage3", text: "Observe." })
  )
);
ui.append(g7b);

/* 7c — 387 tests passing */
const gridCells = [];
const g7cBack = h("div", { id: "g7cBack", class: "scene" });
const testsGrid = h("div", { id: "testsGrid" });
for (let i = 0; i < 387; i += 1) {
  const cell = h("div", { class: "testCell" });
  testsGrid.append(cell);
  gridCells.push(cell);
}
g7cBack.append(testsGrid);
uiBack.append(g7cBack);
const g7c = h(
  "div",
  { id: "g7c", class: "scene" },
  h(
    "div",
    { id: "g7cCount" },
    h("div", { id: "testsNumber", text: "0" }),
    h("div", { id: "testsCaption", text: "TESTS PASSING" }),
    h("div", { id: "testsSub" }, "Rate-limited · budgeted", h("br"), "read-only")
  ),
  h(
    "div",
    { id: "credit7c" },
    "Powered by ",
    h("b", { text: "CoinGecko" }),
    " API"
  )
);
ui.append(g7c);

/* 8a — beat-cut montage of the live app */
const montageShots = [
  { src: "assets/not-observed.jpg", label: "THE NOT-OBSERVED STATE" },
  { src: "assets/bonk-top.jpg", label: "THE REPORT" },
  { src: "assets/bonk-findings.jpg", label: "KEY FINDINGS" },
  { src: "assets/home-hero.jpg", label: "THE LIVE APP" },
];
const g8a = h("div", { id: "g8a", class: "scene" });
const montageEls = montageShots.map((shot, i) =>
  h(
    "div",
    { class: "montageWrap", id: `montage${i}` },
    h("img", { class: "montageShot", src: shot.src, alt: "" }),
    h("div", { id: "g8aLabel", text: shot.label })
  )
);
g8a.append(...montageEls);
ui.append(g8a);
qa(".montageWrap").forEach((el) => {
  el.style.position = "absolute";
  el.style.inset = "0";
});

/* 8b — three slabs, one per bar */
const g8b = h("div", { id: "g8b", class: "scene" });
ui.append(g8b);
const g8bText = h("div", { id: "g8bText", class: "scene" });
const slabRows = [
  { y: 286, text: "No invented numbers.", hot: false, icon: "hash" },
  { y: 466, text: "No predictions.", hot: false, icon: "ball" },
  { y: 646, text: "Just the launch, measured.", hot: true, icon: "ruler" },
];
const slabTextEls = [];
const slabIconEls = [];
slabRows.forEach((row, i) => {
  const textEl = h("div", {
    class: `slabText${row.hot ? " hot" : ""}`,
    id: `slabText${i}`,
    style: { top: `${row.y - 38}px`, transform: "none" },
    text: row.text,
  });
  let iconEl;
  if (row.icon === "hash") {
    iconEl = h(
      "div",
      { class: "slabIcon", id: `slabIcon${i}`, style: { top: `${row.y - 75}px`, transform: "none" } },
      h("div", { class: "hashIcon", id: "hashIcon" }, "#", h("div", { class: "strike", id: "hashStrike" }))
    );
  } else if (row.icon === "ball") {
    iconEl = h(
      "div",
      { class: "slabIcon", id: `slabIcon${i}`, style: { top: `${row.y - 75}px`, transform: "none" } },
      h(
        "svg",
        { viewBox: "0 0 120 120" },
        h("circle", { cx: 60, cy: 46, r: 32, fill: "none", stroke: "#9BA48F", "stroke-width": 6 }),
        h("rect", { x: 42, y: 86, width: 36, height: 12, rx: 4, fill: "#9BA48F" }),
        h("line", {
          id: "ballStrike",
          x1: 16,
          y1: 18,
          x2: 104,
          y2: 104,
          stroke: "#F2917F",
          "stroke-width": 9,
          "stroke-linecap": "round",
          "stroke-dasharray": "130",
          "stroke-dashoffset": "130",
        })
      )
    );
  } else {
    iconEl = h(
      "div",
      { class: "slabIcon", id: `slabIcon${i}`, style: { top: `${row.y - 75}px`, transform: "none" } },
      h(
        "svg",
        { viewBox: "0 0 120 120", style: { transform: "rotate(-20deg)" } },
        h("rect", { x: 14, y: 34, width: 92, height: 44, rx: 5, fill: "none", stroke: "#131703", "stroke-width": 7 }),
        ...[18, 32, 46, 60, 74, 88, 100].map((x) =>
          h("line", { x1: x, y1: 34, x2: x, y2: 46, stroke: "#131703", "stroke-width": 4, "stroke-linecap": "round" })
        )
      )
    );
  }
  g8bText.append(textEl, iconEl);
  slabTextEls.push(textEl);
  slabIconEls.push(iconEl);
});
ui.append(g8bText);

/* 8c — end card */
const g8c = h(
  "div",
  { id: "g8c", class: "scene" },
  h(
    "div",
    { id: "g8cText" },
    h("div", { id: "endWordmark", text: "Rigzy" }),
    h("div", { id: "endLine", text: "Less hype. More evidence." }),
    h("div", { id: "endUrl", text: "rigzy.vercel.app" }),
    h("div", { id: "endRepo", text: "github.com/Azeru548/rigzy · Long Tail · Analytics, Data & Media" }),
    h("div", { id: "endCredit" }, "Powered by ", h("b", { text: "CoinGecko" }), " API")
  )
);
ui.append(g8c);
const logoGlint = h("div", { id: "logoGlint" });
ui.append(logoGlint);

/* ------------------------------------------------------------------ */
/* Build Three.js objects                                              */
/* ------------------------------------------------------------------ */
const coinGroup = new THREE.Group();
coinGroup.position.set(wx(1508), wy(520), 0);
scene.add(coinGroup);
const coinFaceCanvas = document.createElement("canvas");
coinFaceCanvas.width = 512;
coinFaceCanvas.height = 512;
const coinCtx = coinFaceCanvas.getContext("2d");
coinCtx.fillStyle = "#b8f36b";
coinCtx.fillRect(0, 0, 512, 512);
coinCtx.strokeStyle = "#10120f";
coinCtx.lineWidth = 18;
coinCtx.beginPath();
coinCtx.arc(256, 256, 218, 0, Math.PI * 2);
coinCtx.stroke();
coinCtx.fillStyle = "#10120f";
coinCtx.font = "900 112px Archivo, sans-serif";
coinCtx.textAlign = "center";
coinCtx.textBaseline = "middle";
coinCtx.fillText("POPPY", 256, 262);
const coinFaceTexture = new THREE.CanvasTexture(coinFaceCanvas);
coinFaceTexture.colorSpace = THREE.SRGBColorSpace;
const coinSideMat = new THREE.MeshStandardMaterial({ color: 0x7ea84a, roughness: 0.5, metalness: 0.25 });
const coinFaceMat = new THREE.MeshStandardMaterial({ map: coinFaceTexture, roughness: 0.4, metalness: 0.2, emissive: 0x1a240c, emissiveIntensity: 0.35 });
const coinGeo = new THREE.CylinderGeometry(168, 168, 26, 64);
const coins = [];
for (let i = 0; i < 12; i += 1) {
  const mesh = new THREE.Mesh(coinGeo, [coinSideMat, coinFaceMat, coinFaceMat]);
  mesh.rotation.x = Math.PI / 2;
  mesh.userData = { finalY: (i - 5.5) * 36 };
  coinGroup.add(mesh);
  coins.push(mesh);
}

/* particles for 1c */
const PARTICLE_COUNT = 900;
const particlePositions = new Float32Array(PARTICLE_COUNT * 3);
const particleStart = [];
const particleEnd = [];
const particlePhase = [];
for (let i = 0; i < PARTICLE_COUNT; i += 1) {
  particleStart.push({
    x: wx(1508) + (Math.random() - 0.5) * 360,
    y: wy(520) + (Math.random() - 0.5) * 460,
    z: (Math.random() - 0.5) * 130,
  });
  const phoneRect = { x0: wx(788), x1: wx(1132), y0: wy(132), y1: wy(908) };
  particleEnd.push({
    x: lerp(phoneRect.x0, phoneRect.x1, Math.random()),
    y: lerp(phoneRect.y0, phoneRect.y1, Math.random()),
    z: 40,
  });
  particlePhase.push(Math.random() * Math.PI * 2);
}
const particleGeo = new THREE.BufferGeometry();
particleGeo.setAttribute("position", new THREE.BufferAttribute(particlePositions, 3));
const particleMat = new THREE.PointsMaterial({
  color: 0xb8f36b,
  size: 10,
  transparent: true,
  opacity: 0,
  depthWrite: false,
  blending: THREE.AdditiveBlending,
  sizeAttenuation: true,
});
const particlePoints = new THREE.Points(particleGeo, particleMat);
particlePoints.frustumCulled = false;
particlePoints.visible = false;
scene.add(particlePoints);

/* 2a — torus stopwatch */
const stopwatch = new THREE.Group();
stopwatch.position.set(wx(1390), wy(520), 0);
scene.add(stopwatch);
const stopDimRing = new THREE.Mesh(
  new THREE.TorusGeometry(200, 20, 24, 200),
  new THREE.MeshBasicMaterial({ color: 0x2a2f26 })
);
stopwatch.add(stopDimRing);
const stopArcMat = new THREE.ShaderMaterial({
  uniforms: { uColor: { value: new THREE.Color(0xb8f36b) }, uProgress: { value: 1 } },
  vertexShader: `varying vec3 vPos; void main(){ vPos = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
  fragmentShader: `
    varying vec3 vPos;
    uniform vec3 uColor;
    uniform float uProgress;
    void main() {
      float a = atan(vPos.y, vPos.x);
      if (a < 0.0) a += 6.28318530718;
      if (a / 6.28318530718 > uProgress) discard;
      gl_FragColor = vec4(uColor, 1.0);
    }
  `,
  side: THREE.DoubleSide,
});
const stopArc = new THREE.Mesh(new THREE.TorusGeometry(200, 20, 24, 240), stopArcMat);
stopwatch.add(stopArc);
for (let i = 0; i < 30; i += 1) {
  const major = i % 5 === 0;
  const angle = (i / 30) * Math.PI * 2;
  const tick = new THREE.Mesh(
    new THREE.BoxGeometry(3, major ? 22 : 10, 3),
    new THREE.MeshBasicMaterial({ color: major ? 0x9ba48f : 0x3a4034 })
  );
  tick.position.set(Math.cos(angle) * 250, Math.sin(angle) * 250, 0);
  tick.rotation.z = angle - Math.PI / 2;
  stopwatch.add(tick);
}

/* 2b — magnifier */
const magnifier = new THREE.Group();
const magRing = new THREE.Mesh(new THREE.TorusGeometry(84, 13, 20, 64), new THREE.MeshBasicMaterial({ color: 0xb8f36b }));
magnifier.add(magRing);
const magLens = new THREE.Mesh(
  new THREE.CircleGeometry(80, 48),
  new THREE.MeshBasicMaterial({ color: 0xe5e9df, transparent: true, opacity: 0.12, side: THREE.DoubleSide, depthWrite: false })
);
magnifier.add(magLens);
const magHandle = new THREE.Mesh(new THREE.CapsuleGeometry(11, 120, 8, 16), new THREE.MeshBasicMaterial({ color: 0xb8f36b }));
magHandle.position.set(75, -85, 0);
magHandle.rotation.z = -2.42;
magnifier.add(magHandle);
magnifier.position.set(wx(1040), wy(170), 140);
magnifier.visible = false;
scene.add(magnifier);

/* 3d — gyroscope loader */
const gyro = new THREE.Group();
gyro.position.set(wx(1500), wy(520), 0);
scene.add(gyro);
const gyroRings = [
  { radius: 170, tube: 8, color: 0xb8f36b, sx: 0.3, sy: 0.7, sz: 0.4 },
  { radius: 130, tube: 6, color: 0x9ba48f, sx: -0.5, sy: 0.4, sz: 0.6 },
  { radius: 90, tube: 4, color: 0xe5e9df, sx: 0.6, sy: -0.3, sz: 0.2 },
].map((cfg) => {
  const mesh = new THREE.Mesh(
    new THREE.TorusGeometry(cfg.radius, cfg.tube, 12, 96),
    new THREE.MeshBasicMaterial({ color: cfg.color })
  );
  gyro.add(mesh);
  return { mesh, ...cfg };
});
const gyroCore = new THREE.Mesh(new THREE.SphereGeometry(26, 32, 16), new THREE.MeshBasicMaterial({ color: 0xb8f36b }));
gyro.add(gyroCore);
const gyroNodes = Array.from({ length: 4 }, (_, i) => {
  const node = new THREE.Mesh(new THREE.SphereGeometry(14, 16, 8), new THREE.MeshBasicMaterial({ color: 0xe5e9df }));
  gyro.add(node);
  return node;
});
gyro.visible = false;

/* 3f — 398 pool nodes orbiting the mint */
const orbitGroup = new THREE.Group();
orbitGroup.position.set(wx(1310), wy(520), 0);
scene.add(orbitGroup);
const orbitData = [];
for (let i = 1; i < 398; i += 1) {
  const ring = i % 3;
  const rx = 240 + ring * 85;
  const ry = 125 + ring * 48;
  const angle = (i / 398) * Math.PI * 2 + ring * 0.7;
  orbitData.push({
    i,
    x: Math.cos(angle) * rx,
    y: Math.sin(angle) * ry,
    z: 60 * Math.sin(i * 1.3),
  });
}
const orbitPositions = new Float32Array(orbitData.length * 3);
const orbitColors = new Float32Array(orbitData.length * 3);
orbitData.forEach((node, index) => {
  orbitPositions[index * 3] = node.x;
  orbitPositions[index * 3 + 1] = node.y;
  orbitPositions[index * 3 + 2] = node.z;
  orbitColors[index * 3] = 0.22;
  orbitColors[index * 3 + 1] = 0.25;
  orbitColors[index * 3 + 2] = 0.2;
});
const orbitGeo = new THREE.BufferGeometry();
orbitGeo.setAttribute("position", new THREE.BufferAttribute(orbitPositions, 3));
orbitGeo.setAttribute("color", new THREE.BufferAttribute(orbitColors, 3));
const dotCanvas = document.createElement("canvas");
dotCanvas.width = 64;
dotCanvas.height = 64;
const dotCtx = dotCanvas.getContext("2d");
const dotGradient = dotCtx.createRadialGradient(32, 32, 2, 32, 32, 32);
dotGradient.addColorStop(0, "rgba(255,255,255,1)");
dotGradient.addColorStop(0.35, "rgba(255,255,255,0.95)");
dotGradient.addColorStop(1, "rgba(255,255,255,0)");
dotCtx.fillStyle = dotGradient;
dotCtx.fillRect(0, 0, 64, 64);
const dotTexture = new THREE.CanvasTexture(dotCanvas);
const orbitMat = new THREE.PointsMaterial({
  map: dotTexture,
  size: 26,
  vertexColors: true,
  transparent: true,
  depthWrite: false,
  blending: THREE.AdditiveBlending,
  opacity: 1,
});
const orbitPoints = new THREE.Points(orbitGeo, orbitMat);
orbitPoints.frustumCulled = false;
orbitGroup.add(orbitPoints);
const canonicalAngle = -0.35;
const canonicalNode = new THREE.Mesh(
  new THREE.SphereGeometry(15, 32, 16),
  new THREE.MeshBasicMaterial({ color: 0xb8f36b })
);
canonicalNode.position.set(Math.cos(canonicalAngle) * 410, Math.sin(canonicalAngle) * 230, 20);
orbitGroup.add(canonicalNode);
const canonicalGlow = new THREE.Mesh(
  new THREE.SphereGeometry(42, 24, 12),
  new THREE.MeshBasicMaterial({ color: 0xb8f36b, transparent: true, opacity: 0.16, depthWrite: false })
);
canonicalGlow.position.copy(canonicalNode.position);
orbitGroup.add(canonicalGlow);
orbitGroup.visible = false;

/* 4a — bars */
const barGroup = new THREE.Group();
scene.add(barGroup);
const makeBar = (color, xScreen, height) => {
  const geo = new THREE.BoxGeometry(170, 1, 110);
  geo.translate(0, 0.5, 0);
  const mat = new THREE.MeshStandardMaterial({ color, roughness: 0.42, metalness: 0.15 });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.position.set(wx(xScreen), wy(918), 0);
  mesh.scale.y = 0.001;
  mesh.rotation.y = -0.32;
  barGroup.add(mesh);
  mesh.userData.height = height;
  return mesh;
};
const bar1 = makeBar(0xb8f36b, 1290, 520);
const bar7 = makeBar(0xf2917f, 1520, 86);
barGroup.visible = false;

/* 4b — drawdown ribbon */
const ribbonGroup = new THREE.Group();
scene.add(ribbonGroup);
const ribbonCurve = new THREE.CatmullRomCurve3([
  new THREE.Vector3(wx(360), wy(250), 0),
  new THREE.Vector3(wx(520), wy(270), 20),
  new THREE.Vector3(wx(720), wy(340), -10),
  new THREE.Vector3(wx(920), wy(450), 15),
  new THREE.Vector3(wx(1140), wy(560), -15),
  new THREE.Vector3(wx(1360), wy(665), 10),
  new THREE.Vector3(wx(1560), wy(740), -10),
  new THREE.Vector3(wx(1740), wy(780), 0),
]);
const RIBBON_SAMPLES = 180;
const ribbonGeo = new THREE.BufferGeometry();
const ribbonVertices = [];
const ribbonIndices = [];
const ribbonHalf = 13;
for (let i = 0; i < RIBBON_SAMPLES; i += 1) {
  const u = i / (RIBBON_SAMPLES - 1);
  const point = ribbonCurve.getPoint(u);
  const tangent = ribbonCurve.getTangent(u);
  const nx = -tangent.y;
  const ny = tangent.x;
  const len = Math.hypot(nx, ny) || 1;
  ribbonVertices.push(point.x + (nx / len) * ribbonHalf, point.y + (ny / len) * ribbonHalf, point.z);
  ribbonVertices.push(point.x - (nx / len) * ribbonHalf, point.y - (ny / len) * ribbonHalf, point.z);
  if (i < RIBBON_SAMPLES - 1) {
    const a = i * 2;
    ribbonIndices.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
  }
}
ribbonGeo.setAttribute("position", new THREE.Float32BufferAttribute(ribbonVertices, 3));
ribbonGeo.setIndex(ribbonIndices);
ribbonGeo.setDrawRange(0, 0);
const ribbonMat = new THREE.MeshBasicMaterial({ color: 0xf2917f, side: THREE.DoubleSide });
const ribbonMesh = new THREE.Mesh(ribbonGeo, ribbonMat);
ribbonGroup.add(ribbonMesh);
const ribbonHead = new THREE.Mesh(new THREE.SphereGeometry(17, 20, 12), new THREE.MeshBasicMaterial({ color: 0xffd3c9 }));
ribbonGroup.add(ribbonHead);
ribbonGroup.visible = false;

/* 4c — clock */
const clockGroup = new THREE.Group();
clockGroup.position.set(wx(520), wy(520), 0);
scene.add(clockGroup);
const clockFace = new THREE.Mesh(
  new THREE.TorusGeometry(190, 3, 12, 160),
  new THREE.MeshBasicMaterial({ color: 0x2a2f26 })
);
clockGroup.add(clockFace);
for (let i = 0; i < 60; i += 1) {
  const major = i % 5 === 0;
  const angle = (i / 60) * Math.PI * 2 - Math.PI / 2;
  const tick = new THREE.Mesh(
    new THREE.BoxGeometry(major ? 4 : 2, major ? 24 : 10, 3),
    new THREE.MeshBasicMaterial({ color: major ? 0x9ba48f : 0x3a4034 })
  );
  tick.position.set(Math.cos(angle) * 166, Math.sin(angle) * 166, 0);
  tick.rotation.z = angle - Math.PI / 2;
  clockGroup.add(tick);
}
const clockArcMat = new THREE.ShaderMaterial({
  uniforms: { uColor: { value: new THREE.Color(0xb8f36b) }, uProgress: { value: 0 } },
  vertexShader: `varying vec3 vPos; void main(){ vPos = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
  fragmentShader: `
    varying vec3 vPos;
    uniform vec3 uColor;
    uniform float uProgress;
    void main() {
      float a = atan(vPos.x, vPos.y);
      if (a < 0.0) a += 6.28318530718;
      if (a / 6.28318530718 > uProgress) discard;
      gl_FragColor = vec4(uColor, 1.0);
    }
  `,
  side: THREE.DoubleSide,
});
clockGroup.add(new THREE.Mesh(new THREE.TorusGeometry(190, 7, 12, 240), clockArcMat));
const clockHandPivot = new THREE.Group();
clockGroup.add(clockHandPivot);
const clockHandGeo = new THREE.BoxGeometry(6, 150, 6);
clockHandGeo.translate(0, 75, 0);
const clockHand = new THREE.Mesh(clockHandGeo, new THREE.MeshBasicMaterial({ color: 0xe5e9df }));
clockHandPivot.add(clockHand);
const clockCenter = new THREE.Mesh(new THREE.CircleGeometry(12, 32), new THREE.MeshBasicMaterial({ color: 0xb8f36b }));
clockCenter.position.z = 8;
clockGroup.add(clockCenter);
clockGroup.visible = false;

/* 5b — zero shards */
const shardMat = new THREE.MeshBasicMaterial({ color: 0xf2917f, transparent: true, opacity: 1, side: THREE.DoubleSide });
const shards = [];
for (let i = 0; i < 38; i += 1) {
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(60 + Math.random() * 50, 80 + Math.random() * 80), shardMat);
  const x = wx(600 + Math.random() * 700);
  const y = wy(320 + Math.random() * 420);
  mesh.position.set(x, y, 0);
  mesh.userData = {
    startX: x,
    startY: y,
    startZ: 0,
    vx: (Math.random() - 0.5) * 1.6,
    vy: (Math.random() - 0.5) * 1.2,
    vz: 0.5 + Math.random(),
    rx: Math.random() * Math.PI,
    ry: Math.random() * Math.PI,
    rz: Math.random() * Math.PI,
    sx: (Math.random() - 0.5) * 8,
    sy: (Math.random() - 0.5) * 8,
  };
  mesh.visible = false;
  scene.add(mesh);
  shards.push(mesh);
}

/* 5c — the cracked zero */
const zeroRing = new THREE.Group();
zeroRing.position.set(wx(1400), wy(520), 0);
scene.add(zeroRing);
const ringMat = new THREE.MeshStandardMaterial({
  color: 0xb8f36b,
  roughness: 0.36,
  metalness: 0.2,
  emissive: 0x2a3c12,
  emissiveIntensity: 0.35,
});
const makeRingSegment = (startAngle, endAngle) => {
  const shape = new THREE.Shape();
  shape.absarc(0, 0, 220, startAngle, endAngle, false);
  shape.absarc(0, 0, 140, endAngle, startAngle, true);
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: 90,
    bevelEnabled: true,
    bevelSegments: 4,
    steps: 1,
    bevelSize: 6,
    bevelThickness: 6,
  });
  geo.translate(0, 0, -45);
  return new THREE.Mesh(geo, ringMat);
};
const ringLeft = makeRingSegment(Math.PI / 2, (Math.PI * 3) / 2);
const ringTopRight = makeRingSegment(0, Math.PI / 2);
const ringBottomRight = makeRingSegment(-Math.PI / 2, 0);
zeroRing.add(ringLeft, ringTopRight, ringBottomRight);
zeroRing.rotation.z = 0;
zeroRing.visible = false;

/* 6 — skyline of launch columns */
const colGeo = new THREE.BoxGeometry(1, 1, 1);
colGeo.translate(0, 0.5, 0);
const colMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.6, metalness: 0.05 });
const COLUMN_COUNT = 48;
const columns = new THREE.InstancedMesh(colGeo, colMat, COLUMN_COUNT);
columns.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
columns.frustumCulled = false;
const columnsGroup = new THREE.Group();
columnsGroup.position.set(wx(1200), wy(940), 0);
columnsGroup.add(columns);
scene.add(columnsGroup);
const columnData = [];
for (let i = 0; i < COLUMN_COUNT; i += 1) {
  const c = i % 12;
  const r = Math.floor(i / 12);
  const x = (c - 5.5) * 108;
  const z = (r - 1.5) * -120;
  const h = 130 + (((i * 37) % 11) / 10) * 360;
  const matchAge = i % 2 === 0;
  const matchDex = i % 4 === 0 || i % 6 === 0;
  const matchQuote = i % 6 === 0;
  const sinkStart = !matchAge ? 100.3 : !matchDex ? 100.8 : !matchQuote ? 101.3 : null;
  columnData.push({ x, z, h, matchQuote, sinkStart });
  columns.setColorAt(i, tmpColor.set(matchQuote ? 0xb8f36b : 0x3a4034));
}
if (columns.instanceColor) columns.instanceColor.needsUpdate = true;
columns.visible = false;

/* 7a — pipeline */
const stationGroup = new THREE.Group();
scene.add(stationGroup);
const stationXs = [300, 630, 900, 1170, 1430];
const stationMats = stationXs.map((sx) => {
  const mat = new THREE.MeshStandardMaterial({ color: 0x222820, emissive: 0x000000, roughness: 0.4, metalness: 0.25 });
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(22, 22, 30, 24), mat);
  mesh.rotation.x = Math.PI / 2;
  mesh.position.set(wx(sx), wy(540), 0);
  stationGroup.add(mesh);
  return mat;
});
const track = new THREE.Mesh(
  new THREE.BoxGeometry(1280, 5, 10),
  new THREE.MeshBasicMaterial({ color: 0x2a2f26 })
);
track.position.set(wx(880), wy(540), 0);
stationGroup.add(track);
const packets = [0, 1].map((i) => {
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(16, 20, 12), new THREE.MeshBasicMaterial({ color: 0xb8f36b }));
  mesh.visible = false;
  stationGroup.add(mesh);
  return mesh;
});
stationGroup.visible = false;

/* 7c — shield with a check */
const shieldGroup = new THREE.Group();
shieldGroup.position.set(wx(1370), wy(490), 0);
scene.add(shieldGroup);
const shieldShape = new THREE.Shape();
shieldShape.moveTo(-95, 85);
shieldShape.lineTo(95, 85);
shieldShape.lineTo(95, 15);
shieldShape.bezierCurveTo(95, -55, 42, -88, 0, -105);
shieldShape.bezierCurveTo(-42, -88, -95, -55, -95, 15);
shieldShape.closePath();
const shieldGeo = new THREE.ExtrudeGeometry(shieldShape, {
  depth: 38,
  bevelEnabled: true,
  bevelSegments: 5,
  steps: 1,
  bevelSize: 7,
  bevelThickness: 7,
});
shieldGeo.translate(0, 0, -19);
const shieldMat = new THREE.MeshStandardMaterial({
  color: 0xb8f36b,
  roughness: 0.3,
  metalness: 0.2,
  emissive: 0x2a3c12,
  emissiveIntensity: 0.35,
});
const shieldMesh = new THREE.Mesh(shieldGeo, shieldMat);
shieldGroup.add(shieldMesh);
const checkCanvas = document.createElement("canvas");
checkCanvas.width = 256;
checkCanvas.height = 256;
const checkCtx = checkCanvas.getContext("2d");
checkCtx.strokeStyle = "#10120f";
checkCtx.lineWidth = 30;
checkCtx.lineCap = "round";
checkCtx.lineJoin = "round";
checkCtx.beginPath();
checkCtx.moveTo(58, 138);
checkCtx.lineTo(108, 188);
checkCtx.lineTo(202, 78);
checkCtx.stroke();
const checkTexture = new THREE.CanvasTexture(checkCanvas);
const checkMesh = new THREE.Mesh(
  new THREE.PlaneGeometry(128, 128),
  new THREE.MeshBasicMaterial({ map: checkTexture, transparent: true, depthWrite: false })
);
checkMesh.position.set(0, -8, 34);
shieldGroup.add(checkMesh);
shieldGroup.visible = false;

/* 8b — three slabs */
const slabGeo = new THREE.BoxGeometry(1680, 150, 44);
const slabMeshes = slabRows.map((row, i) => {
  const mat = new THREE.MeshStandardMaterial({
    color: row.hot ? 0xb8f36b : 0x191d18,
    roughness: row.hot ? 0.35 : 0.55,
    metalness: 0.15,
  });
  const mesh = new THREE.Mesh(slabGeo, mat);
  mesh.position.set(0, wy(row.y), 0);
  mesh.visible = false;
  scene.add(mesh);
  return mesh;
});

/* 8c — 3D three-bar logo */
const logoGroup = new THREE.Group();
logoGroup.position.set(wx(540), wy(520), 0);
scene.add(logoGroup);
const makeRoundedBar = (w, h, r, depth) => {
  const shape = new THREE.Shape();
  const x = -w / 2;
  const y = -h / 2;
  shape.moveTo(x + r, y);
  shape.lineTo(x + w - r, y);
  shape.quadraticCurveTo(x + w, y, x + w, y + r);
  shape.lineTo(x + w, y + h - r);
  shape.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  shape.lineTo(x + r, y + h);
  shape.quadraticCurveTo(x, y + h, x, y + h - r);
  shape.lineTo(x, y + r);
  shape.quadraticCurveTo(x, y, x + r, y);
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth,
    bevelEnabled: true,
    bevelSegments: 5,
    steps: 1,
    bevelSize: 4,
    bevelThickness: 4,
  });
  geo.translate(0, 0, -depth / 2);
  return geo;
};
const logoMat = new THREE.MeshStandardMaterial({
  color: 0xb8f36b,
  roughness: 0.32,
  metalness: 0.25,
  emissive: 0x1c290d,
  emissiveIntensity: 0.3,
});
const logoBars = [
  { x: -96, y: -66, w: 48, h: 108 },
  { x: 0, y: -30, w: 48, h: 180 },
  { x: 96, y: 6, w: 48, h: 252 },
].map((bar) => {
  const mesh = new THREE.Mesh(makeRoundedBar(bar.w, bar.h, 10, 48), logoMat);
  mesh.position.set(bar.x, bar.y, 0);
  logoGroup.add(mesh);
  return mesh;
});
logoGroup.visible = false;

/* ------------------------------------------------------------------ */
/* Timeline                                                            */
/* ------------------------------------------------------------------ */
gsap.set(".scene", { autoAlpha: 0 });
gsap.set(
  "#fieldOverlay, #keyStrip, #slotMarker, #logoGlint, #reasonCallout, #g5cSmall, #g8bText, #g6cSub, #g6cLine1, #g6cLine2, #slotLabel, #g6bCount, #g6aSub, #g6aTitle, #cohortPanelWrap, #credit3e, #credit7c, #g7aTitle, #pipeSub, #loadingResolve, #loadingGyroHint, #loadingScan, #endWordmark, #endLine, #endUrl, #endRepo, #endCredit",
  { autoAlpha: 0 }
);
gsap.set("#cursor, .trailDot, .clickRing, .rippleRing, #buttonFlash, #pushNode", { opacity: 0 });
gsap.set("#lookupShotFocus", { autoAlpha: 0 });
gsap.set("#g1bL1, #g1bL2, #g1bL3, #aud1, #aud2", { autoAlpha: 0 });
gsap.set("#g6cSub", { autoAlpha: 0 });
gsap.set("#mintUnderline", { scaleX: 0, autoAlpha: 0 });

const tl = gsap.timeline({ paused: true, defaults: { ease: "power3.out" } });

function addScene(selector, start, end, { fadeIn = 0.12, fadeOut = 0.12 } = {}) {
  if (start <= 0) {
    tl.set(selector, { autoAlpha: 1 }, 0);
  } else {
    tl.set(selector, { autoAlpha: 0 }, 0);
    if (fadeIn > 0) tl.to(selector, { autoAlpha: 1, duration: fadeIn, ease: "power2.out" }, start);
    else tl.set(selector, { autoAlpha: 1 }, start);
  }
  if (end !== null && end !== undefined) {
    if (fadeOut > 0) tl.to(selector, { autoAlpha: 0, duration: fadeOut, ease: "power2.in" }, end - fadeOut);
    else tl.set(selector, { autoAlpha: 0 }, end);
  }
}

/* scene 1a */
addScene("#g1aBack", 0, 4, { fadeIn: 0.01, fadeOut: 0.14 });
addScene("#g1a", 0, 4, { fadeIn: 0.01, fadeOut: 0.14 });
tl.fromTo(poppy[0].item, { autoAlpha: 0, scale: 2.8, y: -30 }, { autoAlpha: 1, scale: 1, y: 0, duration: 0.3, ease: "power4.out" }, 0);
for (let i = 1; i < poppy.length; i += 1) {
  tl.fromTo(
    poppy[i].item,
    { autoAlpha: 0, scale: 1.9, y: 36 },
    { autoAlpha: 1, scale: 1, y: 0, duration: 0.34, ease: "back.out(1.6)" },
    i * EIGHTH
  );
}

/* scene 1b */
tl.set("#g1bText", { autoAlpha: 0 }, 0);
tl.set("#g1bText", { autoAlpha: 1 }, 4);
["#g1bL1", "#g1bL2", "#g1bL3"].forEach((sel, i) => {
  tl.fromTo(sel, { autoAlpha: 0, y: 46 }, { autoAlpha: 1, y: 0, duration: 0.34, ease: "power3.out" }, 4 + i * 0.5);
});
tl.to("#g1bText", { autoAlpha: 0, y: -34, duration: 0.4, ease: "power2.in" }, 8.0);

/* scene 1c */
tl.set("#g1cBack", { autoAlpha: 0 }, 0);
tl.set("#g1cText", { autoAlpha: 0 }, 0);
tl.to("#g1cBack", { autoAlpha: 1, duration: 0.3, ease: "power2.out" }, 8.15);
tl.fromTo(
  "#phone1",
  { scale: 0.72, y: 44, rotationX: 10 },
  { scale: 1, y: 0, rotationX: 0, duration: 0.85, ease: "back.out(1.3)" },
  8.35
);
tl.to("#phone1", { scale: 1.035, duration: 3.2, ease: "none" }, 8.75);
tl.to("#g1cText", { autoAlpha: 1, duration: 0.3, ease: "power2.out" }, 9.1);
tl.to("#g1cBack", { autoAlpha: 0, duration: 0.16, ease: "power2.in" }, 11.84);
tl.to("#g1cText", { autoAlpha: 0, duration: 0.16, ease: "power2.in" }, 11.84);
addFloater(phone1, 6, 0.8, 0.8);

/* scene 2a */
addScene("#g2a", 12, 16, { fadeIn: 0.01, fadeOut: 0.12 });
tl.fromTo("#aud1", { autoAlpha: 0, y: 42 }, { autoAlpha: 1, y: 0, duration: 0.32, ease: "power3.out" }, 12.0);
tl.fromTo("#aud2", { autoAlpha: 0, y: 42 }, { autoAlpha: 1, y: 0, duration: 0.32, ease: "power3.out" }, 12.5);

/* scene 2b */
addScene("#g2bBack", 16, 21, { fadeIn: 0.01, fadeOut: 0.01 });
addScene("#g2bText", 16, 21, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo(
  card1,
  { autoAlpha: 0, y: 70, rotationY: -40, rotationX: 6, rotationZ: -2 },
  { autoAlpha: 1, y: 0, rotationY: -14, rotationX: 6, rotationZ: -2, duration: 0.6, ease: "power3.out" },
  16.05
);
tl.fromTo(
  card2,
  { autoAlpha: 0, y: 70, rotationY: -40, rotationX: 5, rotationZ: 2 },
  { autoAlpha: 1, y: 0, rotationY: -10, rotationX: 5, rotationZ: 2, duration: 0.6, ease: "power3.out" },
  16.4
);
["#g2bText .g2bTitle"].forEach(() => {});
tl.fromTo("#g2bText .g2bTitle", { autoAlpha: 0, y: 36 }, { autoAlpha: 1, y: 0, duration: 0.32, stagger: EIGHTH, ease: "power3.out" }, 16.0);
/* 2b — magnifier */
tl.fromTo(
  magnifier.position,
  { x: wx(1040), y: wy(170), z: 140 },
  { x: wx(1500), y: wy(640), z: 160, duration: 3.2, ease: "power1.inOut" },
  16.4
);
for (const [sel, at] of [["#cardName", 17.5], ["#cardChart", 18.5]]) {
  const lines = [...q(sel).querySelectorAll("line")];
  tl.to(lines, { strokeDashoffset: 0, duration: 0.22, stagger: 0.04, ease: "power2.out" }, at);
  tl.to(sel, { x: 8, duration: 0.05, yoyo: true, repeat: 3, ease: "power1.inOut" }, at);
}

/* scene 2c */
addScene("#g2c", 21, 26, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo(
  "#homePlane2c",
  { autoAlpha: 0, y: 40, rotationY: 14, scale: 0.94 },
  { autoAlpha: 1, y: 0, rotationY: 8, scale: 1, duration: 0.6, ease: "power3.out" },
  21.0
);
const planeScale2c = 920 / W;
const helpStartX = 74 + helpPx.x * planeScale2c;
const helpStartY = 202 + helpPx.y * planeScale2c;
tl.fromTo(
  "#mintIdentity",
  { autoAlpha: 0, x: helpStartX - 1030, y: helpStartY - 320, scale: 0.15, transformOrigin: "left top" },
  { autoAlpha: 1, x: 0, y: 0, scale: 1, duration: 0.8, ease: "power3.out" },
  21.05
);
tl.fromTo("#mintUnderline", { scaleX: 0, autoAlpha: 0 }, { scaleX: 1, autoAlpha: 1, duration: 0.7, ease: "power3.inOut" }, 21.75);

/* scene 3 — live lookup */
addScene("#g3", 26, 38, { fadeIn: 0.01, fadeOut: 0.01 });
tl.set("#lookupTilt", { rotationX: 3, rotationY: -12, scale: 0.94, x: 0, y: -20, z: 0, transformOrigin: "50% 48%" }, 0);
tl.to("#lookupTilt", { rotationX: 0, rotationY: 0, scale: 1, y: 0, duration: 0.7, ease: "power3.inOut" }, 29.55);
tl.set("#lookupZoom", { x: 0, y: 0, scale: 1 }, 0);
const zoomScale = Math.min(3.3, 1860 / Math.max(inputPx.width, 1));
const zoomX = 960 - (inputPx.x + inputPx.width / 2) * zoomScale;
const zoomY = 405 - (inputPx.y + inputPx.height / 2) * zoomScale;
tl.to("#lookupZoom", { x: zoomX, y: zoomY, scale: zoomScale, duration: 0.95, ease: "power3.inOut" }, 29.65);
const rowLeft = inputPx.x;
const rowRight = buttonPx.x + buttonPx.width;
const rowWidth = Math.max(buttonPx.right - inputPx.x, inputPx.width + buttonPx.width + 10);
const clickScale = Math.min(2.65, 1860 / rowWidth);
const rowCenter = (rowLeft + rowRight) / 2;
const clickX = 930 - rowCenter * clickScale;
const clickY = 388 - (inputPx.y + inputPx.height / 2) * clickScale;
tl.to("#lookupZoom", { x: clickX, y: clickY, scale: clickScale, duration: 0.7, ease: "power3.inOut" }, 34.2);
tl.to("#lookupTilt", { z: -260, rotationX: 8, scale: 0.86, y: 74, duration: 0.45, ease: "power2.in" }, 35.35);
tl.to("#lookupShotFocus", { autoAlpha: 1, duration: 0.15, ease: "power1.out" }, 28.0);
tl.to("#fieldOverlay", { autoAlpha: 1, duration: 0.15, ease: "power1.out" }, 29.3);
tl.to("#keyStrip", { autoAlpha: 1, duration: 0.15, ease: "power1.out" }, 29.35);

/* 3d — loading */
addScene("#g3dBack", 38, 42, { fadeIn: 0.01, fadeOut: 0.02 });
addScene("#g3d", 38, 42, { fadeIn: 0.01, fadeOut: 0.02 });
tl.fromTo("#loadingShot", { scale: 1.02, y: -8 }, { scale: 1, y: 0, duration: 1.0, ease: "power2.out" }, 38.0);
tl.fromTo("#loadingScan", { autoAlpha: 0, y: 0 }, { autoAlpha: 0.7, duration: 0.2, ease: "power1.out" }, 38.1);
tl.to("#loadingScan", { y: 1080, duration: 3.6, ease: "none" }, 38.2);
tl.to("#loadingResolve", { autoAlpha: 1, duration: 0.2 }, 38.2);
tl.to("#loadingResolve", { autoAlpha: 0.45, duration: 0.4, yoyo: true, repeat: 7, ease: "sine.inOut" }, 38.4);
tl.to("#loadingGyroHint", { autoAlpha: 1, duration: 0.3 }, 38.3);
tl.to("#loadingShot", { scale: 1.01, duration: 3.4, ease: "power1.inOut" }, 38.6);

/* 3e — report */
addScene("#g3eBack", 42, 50, { fadeIn: 0.25, fadeOut: 0.2 });
addScene("#g3e", 42, 50, { fadeIn: 0.01, fadeOut: 0.2 });
tl.fromTo(
  "#reportPlane",
  { scale: 1.04, y: -10, rotationX: 2 },
  { scale: 0.94, y: 0, rotationX: 0, duration: 1.2, ease: "power2.out" },
  42.0
);
factCards.forEach((card, i) => {
  const fact = factData[i];
  tl.fromTo(
    card,
    { autoAlpha: 0, x: 280 - fact.x, y: 320 - fact.y, scale: 0.42, rotationY: 30 },
    { autoAlpha: 1, x: 0, y: 0, scale: 1, rotationY: 0, duration: 0.58, ease: "power3.out" },
    42.0 + i * EIGHTH
  );
});
pills.forEach((pill, i) => {
  tl.fromTo(pill, { autoAlpha: 0, scale: 1.35 }, { autoAlpha: 1, scale: 1, duration: 0.3, ease: "back.out(1.7)" }, 43.5 + i * EIGHTH);
});
tl.fromTo("#credit3e", { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.4 }, 42.2);
tl.to("#fPools", { scale: 1.16, y: -40, duration: 0.42, ease: "power2.inOut" }, 49.05);
tl.to("#fPools", { rotationY: 180, autoAlpha: 0, duration: 0.4, ease: "power2.in" }, 49.42);
tl.to(factCards.filter((c) => c.id !== "fPools"), { autoAlpha: 0, duration: 0.3, stagger: 0.04 }, 49.4);

/* 3f — orbit */
addScene("#g3f", 50, 58, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo("#orbitCount", { autoAlpha: 0, y: 30 }, { autoAlpha: 1, y: 0, duration: 0.45, ease: "power3.out" }, 50.1);
tl.fromTo("#g3f .orbitMeta", { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.4, stagger: EIGHTH, ease: "power3.out" }, 50.4);

/* scene 4a */
addScene("#g4a", 58, 64, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo(bar1.scale, { y: 0.001 }, { y: 520, duration: 1.1, ease: "power3.out" }, 58.0);
tl.fromTo(bar7.scale, { y: 0.001 }, { y: 86, duration: 1.1, ease: "power3.out" }, 58.15);
tl.fromTo("#bigDecay", { autoAlpha: 0, scale: 1.55 }, { autoAlpha: 1, scale: 1, duration: 0.36, ease: "power4.out" }, 60.0);
tl.fromTo("#decayCaption", { autoAlpha: 0, y: 20 }, { autoAlpha: 1, y: 0, duration: 0.35, ease: "power3.out" }, 60.15);
tl.fromTo("#decayChip", { autoAlpha: 0, scale: 1.3 }, { autoAlpha: 1, scale: 1, duration: 0.32, ease: "back.out(1.7)" }, 60.5);
tl.fromTo("#barLabel1", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.3 }, 59.0);
tl.fromTo("#barLabel7", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.3 }, 59.3);

/* scene 4b */
addScene("#g4b", 64, 71, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo("#peakLabel", { autoAlpha: 0, y: 20 }, { autoAlpha: 1, y: 0, duration: 0.32 }, 64.25);
tl.fromTo("#troughLabel", { autoAlpha: 0, y: 20 }, { autoAlpha: 1, y: 0, duration: 0.32 }, 67.9);
tl.fromTo("#dropBig", { autoAlpha: 0, scale: 1.3 }, { autoAlpha: 1, scale: 1, duration: 0.4, ease: "power3.out" }, 65.0);

/* scene 4c */
addScene("#g4c", 71, 78, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo("#clock43", { autoAlpha: 0, scale: 0.8 }, { autoAlpha: 1, scale: 1, duration: 0.35, ease: "power3.out" }, 73.55);
tl.fromTo("#clockMeta", { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.35 }, 73.85);
tl.fromTo("#tileWindow", { autoAlpha: 0, x: 90 }, { autoAlpha: 1, x: 0, duration: 0.65, ease: "power3.out" }, 71.05);
tl.fromTo("#tileWindowCaption", { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.4 }, 71.5);

/* scene 5a */
addScene("#g5a", 78, 83, { fadeIn: 0.25, fadeOut: 0.01 });
tl.fromTo("#tile5aWrap", { scale: 1.0 }, { scale: 1.05, duration: 4.75, ease: "power1.inOut" }, 78.0);

/* scene 5b */
addScene("#g5b", 83, 88, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo("#zero5b", { autoAlpha: 0, scale: 0.55, y: 60 }, { autoAlpha: 1, scale: 1, y: 0, duration: 0.45, ease: "back.out(1.6)" }, 83.0);
tl.fromTo("#zeroStrike", { scaleX: 0, autoAlpha: 0 }, { scaleX: 1, autoAlpha: 1, duration: 0.26, ease: "power2.out" }, 84.5);
tl.to("#zero5b", { autoAlpha: 0, duration: 0.08 }, 85.2);
tl.to("#zeroStrike", { autoAlpha: 0, duration: 0.08 }, 85.2);

/* scene 5c */
addScene("#g5c", 88, 94, { fadeIn: 0.01, fadeOut: 0.01 });
["#miss1", "#miss2", "#miss3"].forEach((sel, i) => {
  tl.fromTo(sel, { autoAlpha: 0, y: 42 }, { autoAlpha: 1, y: 0, duration: 0.34, ease: "power3.out" }, 88 + i * 0.5);
});
tl.fromTo("#reasonCallout", { autoAlpha: 0, scaleX: 0 }, { autoAlpha: 1, scaleX: 1, duration: 0.35, ease: "power2.out" }, 90.0);
tl.fromTo("#reasonTag", { autoAlpha: 0, x: 30 }, { autoAlpha: 1, x: 0, duration: 0.4, ease: "power3.out" }, 90.12);
tl.to("#g5cSmall", { autoAlpha: 1, duration: 0.3 }, 90.3);

/* scene 6a / 6b */
addScene("#g6a", 94, 100, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo("#g6aTitle", { autoAlpha: 0, y: 34 }, { autoAlpha: 1, y: 0, duration: 0.4, ease: "power3.out" }, 94.15);
tl.fromTo("#g6aSub", { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.35 }, 94.35);
addScene("#g6b", 100, 108, { fadeIn: 0.01, fadeOut: 0.01 });
chips.forEach((chip, i) => {
  tl.fromTo(chip, { autoAlpha: 0, scale: 1.4 }, { autoAlpha: 1, scale: 1, duration: 0.28, ease: "back.out(1.8)" }, 100.0 + i * 0.5);
});
tl.fromTo("#g6bCount", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.35 }, 102.2);

/* scene 6c */
addScene("#g6c", 108, 118, { fadeIn: 0.2, fadeOut: 0.01 });
tl.fromTo("#g6cLine1", { autoAlpha: 0, y: 30 }, { autoAlpha: 1, y: 0, duration: 0.4, ease: "power3.out" }, 108.15);
tl.fromTo("#g6cLine2", { autoAlpha: 0, y: 30 }, { autoAlpha: 1, y: 0, duration: 0.4, ease: "power3.out" }, 108.45);
tl.fromTo("#g6cSub", { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.4 }, 108.8);
tl.fromTo("#cohortPanelWrap", { autoAlpha: 0, x: 60 }, { autoAlpha: 1, x: 0, duration: 0.6, ease: "power3.out" }, 108.1);
tl.to(cohortSlots, { autoAlpha: 1, duration: 0.02, stagger: 0.015 }, 108.15);
tl.fromTo(slotMarker, { autoAlpha: 0, x: 412.5, y: 520 }, { autoAlpha: 1, x: 412.5, y: 644, duration: 0.45, ease: "bounce.out" }, 108.5);
tl.fromTo("#slotLabel", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.35 }, 108.7);
cohortSlots.forEach((slot, i) => {
  tl.to(slot, { rotation: 88, x: 120 + i * 12, y: -40 - i * 6, autoAlpha: 0, duration: 0.75, ease: "power2.in" }, 116.9 + i * 0.012);
});
tl.to("#g6c", { autoAlpha: 0, duration: 0.15, ease: "power2.in" }, 117.85);

/* scene 7a */
addScene("#g7a", 118, 125, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo("#g7aTitle", { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.35 }, 118.1);
["#pipeApi", "#pipeDiscover", "#pipeResolve", "#pipeObserve", "#pipeCohort"].forEach((sel, i) => {
  tl.fromTo(sel, { autoAlpha: 0, y: 22 }, { autoAlpha: 1, y: 0, duration: 0.34, ease: "power3.out" }, 118.15 + i * 0.12);
});
tl.fromTo("#pipeSub", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.35 }, 118.4);

/* scene 7b */
addScene("#g7b", 125, 132, { fadeIn: 0.01, fadeOut: 0.01 });
slabEls.forEach((slab, i) => {
  tl.fromTo(
    slab,
    { autoAlpha: 0, y: 66, rotationY: -30, rotationX: 2, rotationZ: -1 },
    { autoAlpha: 1, y: 0, rotationY: 14, rotationX: 2, rotationZ: -1, duration: 0.55, ease: "power3.out" },
    125.0 + i * 0.12
  );
});
[...q("#g7bWires").querySelectorAll("path")].forEach((path, i) => {
  tl.to(path, { strokeDashoffset: 0, duration: 0.45, ease: "power2.out" }, 125.6 + i * 0.15);
});
tl.to("#wireHub", { opacity: 1, duration: 0.3 }, 126.3);
["#g7bText .stageLine"].forEach(() => {});
tl.fromTo("#g7bText .stageLine", { autoAlpha: 0, y: 40 }, { autoAlpha: 1, y: 0, duration: 0.4, stagger: 0.5, ease: "power3.out" }, 126.0);

/* scene 7c */
addScene("#g7cBack", 132, 140, { fadeIn: 0.01, fadeOut: 0.01 });
addScene("#g7c", 132, 140, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo("#g7cCount", { autoAlpha: 0, y: 24 }, { autoAlpha: 1, y: 0, duration: 0.4, ease: "power3.out" }, 132.05);
tl.fromTo("#testsCaption", { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.4 }, 132.25);
tl.fromTo("#testsSub", { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.4 }, 132.45);
tl.fromTo("#credit7c", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.4 }, 137.0);

/* scene 8a */
addScene("#g8a", 140, 148, { fadeIn: 0.01, fadeOut: 0.01 });
montageEls.forEach((wrap, i) => {
  const start = 140 + i * 2;
  tl.set(wrap, { autoAlpha: 0 }, 0);
  tl.set(wrap, { autoAlpha: 1 }, start);
  tl.fromTo(wrap, { scale: 1.12, x: i % 2 ? 60 : -60 }, { scale: 1.02, x: 0, y: 0, duration: 2.0, ease: "linear" }, start);
  tl.set(wrap, { autoAlpha: 0 }, start + 2);
});

/* scene 8b */
addScene("#g8b", 148, 158, { fadeIn: 0.01, fadeOut: 0.01 });
addScene("#g8bText", 148, 158, { fadeIn: 0.01, fadeOut: 0.01 });
slabRows.forEach((row, i) => {
  const start = 148 + i * 2;
  tl.fromTo(
    slabTextEls[i],
    { autoAlpha: 0, y: 34 },
    { autoAlpha: 1, y: 0, duration: 0.3, ease: "power3.out" },
    start + 0.34
  );
  tl.fromTo(
    slabIconEls[i],
    { autoAlpha: 0, scale: 0.55 },
    { autoAlpha: 1, scale: 1, duration: 0.32, ease: "back.out(1.7)" },
    start + 0.36
  );
});
tl.fromTo("#hashStrike", { scaleX: 0 }, { scaleX: 1, duration: 0.25, ease: "power2.out" }, 148.6);
tl.to("#ballStrike", { strokeDashoffset: 0, duration: 0.3, ease: "power2.out" }, 150.6);

/* scene 8c */
addScene("#g8c", 158, 166, { fadeIn: 0.01, fadeOut: 0.01 });
tl.fromTo(logoGroup.scale, { x: 0.4, y: 0.4, z: 0.02 }, { x: 1, y: 1, z: 1, duration: 1.15, ease: "back.out(1.4)" }, 158.15);
tl.fromTo(logoGroup.rotation, { x: 0.15, y: -0.8 }, { x: 0.06, y: -0.08, duration: 6.4, ease: "power1.out" }, 158.0);
tl.fromTo("#g8cText", { autoAlpha: 0, x: 80 }, { autoAlpha: 1, x: 0, duration: 0.7, ease: "power3.out" }, 158.2);
tl.fromTo("#endWordmark", { autoAlpha: 0, y: 50 }, { autoAlpha: 1, y: 0, duration: 0.6, ease: "power3.out" }, 158.3);
tl.fromTo("#endLine", { autoAlpha: 0, y: 30 }, { autoAlpha: 1, y: 0, duration: 0.5 }, 158.6);
tl.fromTo("#endUrl", { autoAlpha: 0, y: 20 }, { autoAlpha: 1, y: 0, duration: 0.5 }, 160.0);
tl.fromTo("#endRepo", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.4 }, 160.3);
tl.fromTo("#endCredit", { autoAlpha: 0, y: 16 }, { autoAlpha: 1, y: 0, duration: 0.4 }, 160.6);
tl.fromTo("#logoGlint", { autoAlpha: 0, x: 220 }, { autoAlpha: 0.9, x: 620, duration: 0.8, ease: "power1.inOut" }, 160.6);
tl.to("#logoGlint", { autoAlpha: 0, duration: 0.5 }, 162.4);

/* transitions */
tl.fromTo("#flash", { opacity: 0 }, { opacity: 1, duration: 0.25, ease: "power2.in" }, 139.75);
tl.to("#flash", { opacity: 0, duration: 0.35, ease: "power2.out" }, 140.0);
tl.fromTo("#blackout", { opacity: 0 }, { opacity: 1, duration: 0.55, ease: "power2.in" }, 165.3);
tl.set("#blackout", { opacity: 1 }, 166);

/* 4c tile scroll */
const tileDisplayW = 500;
let tileDisplayH = 1080;
if (previewMeta && previewMeta.width > 0) {
  tileDisplayH = tileDisplayW * (previewMeta.height / previewMeta.width);
}
let tileCenterRatio = previewMeta?.tileCenterRatio;
if (tileCenterRatio === null || tileCenterRatio === undefined || !Number.isFinite(tileCenterRatio)) {
  tileCenterRatio = 0.66;
}
const tileScrollTarget = clamp(tileCenterRatio * tileDisplayH - 420, 0, Math.max(0, tileDisplayH - 840));
tl.fromTo("#tileScroll", { y: 0 }, { y: -tileScrollTarget, duration: 5.6, ease: "power2.out" }, 71.5);

/* ------------------------------------------------------------------ */
/* Dynamic DOM updates                                                 */
/* ------------------------------------------------------------------ */
const timerNum = q("#timerNum");
const testsNumber = q("#testsNumber");
const lookupTypedText = q("#typedText");
const lookupFieldOverlay = q("#fieldOverlay");
const lookupBtnHotspot = q("#btnHotspot");
const lookupCursor = q("#cursor");
const lookupFieldClick = q("#fieldClick");
const lookupButtonFlash = q("#buttonFlash");
const lookupRippleRings = qa(".rippleRing");
const lookupTrailDots = qa(".trailDot");
const lookupGhosts = qa(".ghost");
const keyBarsEls = qa(".keyBar");
const pushNodeEl = q("#pushNode");

const typedStart = 29.5;
const typedInnerWidth = Math.max(0, inputPx.width - 4 - 32);

function bezierPoint(p0, p1, p2, p3, t) {
  const u = 1 - t;
  return {
    x: u * u * u * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t * t * t * p3.x,
    y: u * u * u * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t * t * t * p3.y,
  };
}

function renderDynamic(t) {
  /* 2a timer */
  if (timerNum) {
    const p = clamp((t - 12) / 4);
    timerNum.textContent = `${Math.max(0, Math.ceil(30 * (1 - p)))}s`;
  }

  /* 7c tests counter */
  if (testsNumber) {
    const p = clamp((t - 132.4) / 4.0);
    testsNumber.textContent = String(Math.floor(387 * p));
  }
  if (gridCells.length && t >= 132 && t < 140) {
    const filled = Math.floor(clamp((t - 132.4) / 4.0) * 387);
    for (let i = 0; i < gridCells.length; i += 1) {
      gridCells[i].style.background = i < filled ? "var(--lime)" : "#222820";
    }
  }

  /* 4c tile scroll is handled by GSAP; no extra work */
  /* 6b/6c no dynamic text */

  /* scene 3 lookup */
  if (lookupTypedText) {
    let typedCount = 0;
    for (let i = 0; i < typedChars.length; i += 1) {
      const visible = t >= typedStart + i * SIXTEENTH;
      typedChars[i].style.visibility = visible ? "visible" : "hidden";
      if (visible) typedCount = i + 1;
    }
    const scroll = Math.max(0, typedCount * charW - typedInnerWidth);
    lookupTypedText.style.transform = `translateX(${-scroll}px)`;
  }

  if (keyBarsEls.length) {
    for (let i = 0; i < keyBarsEls.length; i += 1) {
      const age = t - (typedStart + i * SIXTEENTH);
      let opacity = 0.12;
      if (age >= 0 && age < 0.16) opacity = lerp(0.12, 0.95, age / 0.16);
      else if (age >= 0.16) opacity = lerp(0.95, 0.25, clamp((age - 0.16) / 0.4));
      keyBarsEls[i].style.opacity = String(opacity);
    }
  }

  /* live field rect and ghosts */
  let overlayRect = { left: 0, top: 0, width: 1, height: 1 };
  let liveScale = 1;
  if (lookupFieldOverlay && t >= 26 && t < 38) {
    overlayRect = lookupFieldOverlay.getBoundingClientRect();
    const offsetW = lookupFieldOverlay.offsetWidth || 1;
    liveScale = overlayRect.width / offsetW;
  }

  if (lookupGhosts.length && t >= 26 && t < 38) {
    for (let i = 0; i < lookupGhosts.length; i += 1) {
      const ghost = lookupGhosts[i];
      const local = t - (typedStart + i * SIXTEENTH + 0.35);
      if (local < 0 || local > 2.2 || liveScale <= 0) {
        ghost.style.opacity = "0";
        continue;
      }
      const p = clamp(local / 2.2);
      const e = easeOutCubic(p);
      const startX = overlayRect.left + (16 + i * charW) * liveScale;
      const startY = overlayRect.top + overlayRect.height / 2;
      const dx = Math.sin(i * 1.7 + p * 2.2) * (26 + 62 * e) + (i % 2 ? 1 : -1) * 22 * e;
      const dy = -(95 + (i % 5) * 18) * e - Math.sin(p * Math.PI) * 22;
      const ry = (i % 3 - 1) * p * 65;
      const rz = (i % 5 - 2) * p * 20;
      const scale = 0.88 + 0.24 * e;
      const opacity = p < 0.14 ? p / 0.14 : 1 - clamp((p - 0.55) / 0.45);
      ghost.style.fontSize = `${15 * liveScale}px`;
      ghost.style.transform = `translate(${startX + dx}px, ${startY + dy}px) translate(-50%, -50%) perspective(900px) rotateY(${ry}deg) rotateZ(${rz}deg) scale(${scale})`;
      ghost.style.opacity = String(clamp(opacity) * 0.92);
    }
  } else if (lookupGhosts.length) {
    for (const ghost of lookupGhosts) ghost.style.opacity = "0";
  }

  /* cursor + trail */
  if (lookupCursor) {
    let x = 0;
    let y = 0;
    let opacity = 0;
    let trail = 0;
    let trailPath = null;
    let clickProgress = null;

    const inputCX = overlayRect.left + overlayRect.width / 2;
    const inputCY = overlayRect.top + overlayRect.height / 2;

    if (t >= 26.25 && t < 28.45) {
      const u = clamp((t - 26.25) / 1.7);
      const e = easeInOutCubic(u);
      const p0 = { x: 1560, y: 890 };
      const p1 = { x: 1220, y: 870 };
      const p2 = { x: inputCX + 180, y: inputCY + 160 };
      const p3 = { x: inputCX, y: inputCY };
      const pt = bezierPoint(p0, p1, p2, p3, e);
      x = pt.x;
      y = pt.y;
      opacity = 1;
      trail = u;
      trailPath = { p0, p1, p2, p3 };
    } else if (t >= 28.45 && t < 34.25) {
      opacity = 0;
    } else if (t >= 34.25 && t < 35.5) {
      const btnRect = lookupBtnHotspot?.getBoundingClientRect() || { left: 900, top: 500, width: 1, height: 1 };
      const btnCX = btnRect.left + btnRect.width / 2;
      const btnCY = btnRect.top + btnRect.height / 2;
      const textEndX = overlayRect.left + (16 + 43 * charW + charW * 0.5) * liveScale;
      const textEndY = overlayRect.top + overlayRect.height / 2;
      const start = t < 34.25 ? 0 : 1;
      const u = t < 34.3 ? 0 : clamp((t - 34.3) / 0.7);
      const e = easeInOutCubic(u);
      const p0 = { x: textEndX, y: textEndY };
      const p1 = { x: textEndX + 120, y: textEndY - 140 };
      const p2 = { x: btnCX - 120, y: btnCY + 80 };
      const p3 = { x: btnCX, y: btnCY };
      const pt = bezierPoint(p0, p1, p2, p3, e);
      x = pt.x;
      y = pt.y;
      opacity = t >= 34.25 && t < 35.42 ? 1 : 0;
      if (t >= 34.25 && t < 35.5) {
        trail = e;
        trailPath = { p0, p1, p2, p3 };
      }
      if (t >= 35.0 && t < 35.2) opacity = 1;
      if (t >= 35.2 && t < 35.5) opacity = clamp(1 - (t - 35.2) / 0.3);
      if (t >= 35.0) {
        clickProgress = { x: btnCX, y: btnCY };
      }
    }

    lookupCursor.style.transform = `translate(${x - 9}px, ${y - 9}px)`;
    lookupCursor.style.opacity = String(opacity);

    for (let k = 0; k < lookupTrailDots.length; k += 1) {
      const dot = lookupTrailDots[k];
      if (!trailPath || trail <= 0.01) {
        dot.style.opacity = "0";
        continue;
      }
      const uu = clamp(trail - k * 0.035);
      if (uu <= 0) {
        dot.style.opacity = "0";
        continue;
      }
      const pt = bezierPoint(trailPath.p0, trailPath.p1, trailPath.p2, trailPath.p3, easeInOutCubic(uu));
      dot.style.transform = `translate(${pt.x - 4.5}px, ${pt.y - 4.5}px)`;
      dot.style.opacity = String(clamp(0.55 - k * 0.032) * clamp(trail * 6));
    }

    /* click ring on the field at 28.0 */
    if (lookupFieldClick) {
      const local = t - 28.0;
      if (local >= 0 && local < 0.5) {
        const p = clamp(local / 0.5);
        lookupFieldClick.style.transform = `translate(${inputCX - 17}px, ${inputCY - 17}px) scale(${lerp(0.35, 2.6, easeOutCubic(p))})`;
        lookupFieldClick.style.opacity = String(1 - p);
      } else {
        lookupFieldClick.style.opacity = "0";
      }
    }

    /* ripples on the Analyse button at 35.0 */
    lookupRippleRings.forEach((ring, idx) => {
      const local = t - (35.0 + idx * 0.13);
      if (clickProgress && local >= 0 && local < 0.7) {
        const p = clamp(local / 0.7);
        ring.style.transform = `translate(${clickProgress.x - 22}px, ${clickProgress.y - 22}px) scale(${lerp(0.4, 4.8, easeOutCubic(p))})`;
        ring.style.opacity = String((1 - p) * 0.95);
      } else {
        ring.style.opacity = "0";
      }
    });

    /* button flash */
    if (lookupButtonFlash) {
      const btnRect = lookupBtnHotspot?.getBoundingClientRect() || { left: 0, top: 0, width: 1, height: 1 };
      lookupButtonFlash.style.left = `${btnRect.left}px`;
      lookupButtonFlash.style.top = `${btnRect.top}px`;
      lookupButtonFlash.style.width = `${btnRect.width}px`;
      lookupButtonFlash.style.height = `${btnRect.height}px`;
      if (t >= 34.95 && t < 35.36) {
        lookupButtonFlash.style.opacity = String(Math.sin(clamp((t - 34.95) / 0.41) * Math.PI) * 0.95);
      } else {
        lookupButtonFlash.style.opacity = "0";
      }
    }
  }

  /* 3f push node */
  if (pushNodeEl) {
    if (t >= 57.1 && t < 58.15 && state.push) {
      const p = clamp((t - 57.1) / 0.82);
      const scale = lerp(1, 70, easeInCubic(p));
      pushNodeEl.style.transform = `translate(${state.push.x}px, ${state.push.y}px) translate(-50%, -50%) scale(${scale})`;
      pushNodeEl.style.opacity = String(p < 0.98 ? 1 : clamp(1 - (p - 0.98) / 0.02));
    } else {
      pushNodeEl.style.opacity = "0";
    }
  }
}

/* ------------------------------------------------------------------ */
/* Dynamic Three.js updates                                            */
/* ------------------------------------------------------------------ */
const state = { push: null };

function renderThree(t) {
  /* 1b coin tower + 1c particles */
  coinGroup.visible = t >= 4.0 && t < 8.3;
  coins.forEach((coin, i) => {
    const local = t - (4.0 + i * EIGHTH);
    if (local < 0 || t >= 8.3) {
      coin.visible = false;
      return;
    }
    const p = clamp(local / 0.45);
    const e = easeOutCubic(p);
    const finalY = coin.userData.finalY;
    let scale = 1;
    let y = finalY + (1 - e) * 700;
    if (t >= 8.0) {
      const qv = clamp((t - 8.0) / 0.24);
      scale = 1 + qv * 8;
      y = finalY + qv * 40;
      coin.visible = t < 8.26;
    } else {
      coin.visible = true;
    }
    coin.position.set(0, y, 0);
    coin.scale.setScalar(scale);
    coin.rotation.z = (1 - e) * Math.PI * 2 * (i % 2 ? 1 : -1);
  });

  particlePoints.visible = t >= 8.04 && t < 12.0;
  if (particlePoints.visible) {
    const u = clamp((t - 8.06) / 1.9);
    const e = easeInOutCubic(u);
    const positions = particleGeo.attributes.position.array;
    for (let i = 0; i < PARTICLE_COUNT; i += 1) {
      const start = particleStart[i];
      const end = particleEnd[i];
      const phase = particlePhase[i];
      const swirl = Math.sin(u * Math.PI) * 90;
      positions[i * 3] = lerp(start.x, end.x, e) + Math.cos(phase) * swirl;
      positions[i * 3 + 1] = lerp(start.y, end.y, e) + Math.sin(phase) * swirl * 0.6;
      positions[i * 3 + 2] = lerp(start.z, end.z, e) + Math.sin(phase) * swirl;
    }
    particleGeo.attributes.position.needsUpdate = true;
    particleMat.opacity = t < 10.2 ? clamp((t - 8.04) / 0.4) : clamp(1 - (t - 10.2) / 1.6);
  }

  /* 2a stopwatch */
  stopwatch.visible = t >= 12 && t < 16;
  if (stopwatch.visible) {
    const p = clamp((t - 12) / 4);
    stopArcMat.uniforms.uProgress.value = 1 - p;
    stopwatch.rotation.z = 0.02 * Math.sin(t * 1.4);
    stopwatch.scale.setScalar(lerp(0.86, 1, easeOutCubic(clamp((t - 12) / 0.7))));
  }

  /* 2b magnifier */
  magnifier.visible = t >= 16.2 && t < 21.0;
  if (magnifier.visible) {
    magnifier.rotation.z = Math.sin((t - 16.2) * 0.65) * 0.25;
    const pulse = 1 + 0.04 * Math.sin(t * 3.2);
    magnifier.scale.setScalar(pulse);
  }

  /* 3d gyro */
  gyro.visible = t >= 38 && t < 42;
  if (gyro.visible) {
    gyroRings.forEach((ring, i) => {
      ring.mesh.rotation.x = (t - 38) * ring.sx * Math.PI * 2 + i * 0.6;
      ring.mesh.rotation.y = (t - 38) * ring.sy * Math.PI * 2 + i * 0.3;
      ring.mesh.rotation.z = (t - 38) * ring.sz * Math.PI * 2;
    });
    gyroCore.scale.setScalar(1 + 0.14 * Math.sin((t - 38) * 3.4));
    gyroNodes.forEach((node, i) => {
      const a = (t - 38) * 1.5 + (i * Math.PI) / 2;
      const radius = 200 + (i % 2) * 26;
      node.position.set(Math.cos(a) * radius, Math.sin(a) * radius * 0.62, Math.sin(a * 1.3) * 30);
      node.scale.setScalar(1 + 0.2 * Math.sin(a * 2));
    });
    gyro.scale.setScalar(lerp(0.8, 1, easeOutCubic(clamp((t - 38) / 0.6))));
  }

  /* 3f orbit nodes */
  orbitGroup.visible = t >= 50 && t < 58;
  if (orbitGroup.visible) {
    orbitGroup.rotation.x = 0.32;
    orbitGroup.rotation.z = -0.1 + (t - 50) * 0.028;
    const colors = orbitGeo.attributes.color.array;
    for (let j = 0; j < orbitData.length; j += 1) {
      const node = orbitData[j];
      const ignite = 50.45 + (node.i / 398) * 3.2;
      const dim = 54.8 + (node.i / 398) * 1.2;
      let r = 0.22;
      let g = 0.25;
      let b = 0.2;
      if (t >= ignite && t < dim) {
        const flash = clamp(1 - (t - ignite) / 0.22);
        r = lerp(0.72, 1, flash);
        g = lerp(0.95, 1, flash);
        b = lerp(0.42, 0.9, flash);
      } else if (t >= dim) {
        r = 0.18;
        g = 0.2;
        b = 0.16;
      }
      colors[j * 3] = r;
      colors[j * 3 + 1] = g;
      colors[j * 3 + 2] = b;
    }
    orbitGeo.attributes.color.needsUpdate = true;
    orbitMat.opacity = clamp((t - 50.05) / 0.5) * clamp((58 - t) / 0.5);
    canonicalNode.visible = t >= 50.1;
    canonicalGlow.visible = canonicalNode.visible;
    const pulse = 1 + 0.16 * Math.sin((t - 50) * 4.5);
    canonicalNode.scale.setScalar(pulse);
    canonicalGlow.scale.setScalar(pulse * (1 + 0.12 * Math.sin((t - 50) * 2.4)));

    if (t >= 57.1) {
      canonicalNode.updateWorldMatrix(true, false);
      canonicalNode.getWorldPosition(tmpVector);
      tmpVector.project(camera);
      state.push = {
        x: (tmpVector.x * 0.5 + 0.5) * W,
        y: (-tmpVector.y * 0.5 + 0.5) * H,
      };
    }
  } else {
    state.push = null;
  }

  /* 4a bars */
  barGroup.visible = t >= 58 && t < 64;
  if (barGroup.visible) {
    bar1.rotation.y = -0.32 + 0.03 * Math.sin((t - 58) * 1.4);
    bar7.rotation.y = -0.32 + 0.03 * Math.sin((t - 58) * 1.4 + 1);
  }

  /* 4b ribbon */
  ribbonGroup.visible = t >= 64 && t < 71;
  if (ribbonGroup.visible) {
    const p = easeInOutCubic(clamp((t - 64.15) / 4.4));
    ribbonGeo.setDrawRange(0, Math.floor((RIBBON_SAMPLES - 1) * 6 * p));
    const point = ribbonCurve.getPoint(p);
    ribbonHead.position.copy(point);
    ribbonHead.visible = t < 69.3;
    ribbonHead.scale.setScalar(1 + 0.18 * Math.sin((t - 64) * 5));
    ribbonGroup.position.y = lerp(26, -22, p);
    ribbonGroup.rotation.z = lerp(-0.025, 0.03, p);
  }

  /* 4c clock */
  clockGroup.visible = t >= 71 && t < 78;
  if (clockGroup.visible) {
    const p = easeInOutCubic(clamp((t - 71.15) / 2.9));
    const target = (43 / 60) * Math.PI * 2;
    clockHandPivot.rotation.z = -target * p;
    clockArcMat.uniforms.uProgress.value = (43 / 60) * p;
    clockGroup.scale.setScalar(lerp(0.88, 1, easeOutCubic(clamp((t - 71) / 0.6))));
    clockGroup.rotation.z = 0.015 * Math.sin(t * 1.2);
  }

  /* 5b shards */
  const shardsActive = t >= 85.15 && t < 87.8;
  shardMat.opacity = shardsActive ? clamp(1 - (t - 85.15) / 1.2) : 0;
  shards.forEach((mesh) => {
    mesh.visible = shardsActive;
    if (!shardsActive) return;
    const local = t - 85.15;
    const p = clamp(local / 1.1);
    const e = easeOutCubic(p);
    const d = mesh.userData;
    mesh.position.set(d.startX + d.vx * e * 620, d.startY + d.vy * e * 620, d.vz * e * 520);
    mesh.rotation.set(d.rx + d.sx * local, d.ry + d.sy * local, d.rz + d.sx * 0.6 * local);
    mesh.scale.setScalar(lerp(1, 0.25, p));
  });

  /* 5c cracked zero */
  zeroRing.visible = t >= 88 && t < 94;
  if (zeroRing.visible) {
    const inP = easeOutCubic(clamp((t - 88.0) / 0.75));
    const crack = easeInOutCubic(clamp((t - 90.0) / 0.9));
    zeroRing.scale.setScalar(lerp(0.55, 1, inP) * (t > 93.4 ? lerp(1, 1.16, clamp((t - 93.4) / 0.5)) : 1));
    zeroRing.rotation.y = lerp(-0.75, -0.38, inP);
    zeroRing.rotation.x = 0.08;
    ringTopRight.position.set(crack * 46, crack * 78, 0);
    ringTopRight.rotation.z = crack * 0.14;
    ringBottomRight.position.set(crack * 46, -crack * 78, 0);
    ringBottomRight.rotation.z = -crack * 0.14;
    ringLeft.position.set(-crack * 8, 0, 0);
  }

  /* 6 columns */
  columns.visible = t >= 93.6 && t < 118.2;
  if (columns.visible) {
    columnsGroup.visible = true;
    const rise = easeInOutCubic(clamp((t - 93.65) / 6.3));
    columnsGroup.position.set(wx(1200 + 40 * (1 - rise)), wy(940 - 32 * rise), 0);
    columnsGroup.rotation.y = lerp(-0.55, -0.34, rise);
    columnsGroup.rotation.x = lerp(0.18, 0.1, rise);
    columnsGroup.scale.setScalar(lerp(0.82, 1, rise));
    const exitTip = easeInCubic(clamp((t - 116.8) / 1.2));
    for (let i = 0; i < columnData.length; i += 1) {
      const data = columnData[i];
      let sink = 0;
      if (data.sinkStart !== null) {
        sink = easeInOutCubic(clamp((t - data.sinkStart) / 0.7));
      }
      const h = data.h * (1 - sink * 0.965);
      dummy.position.set(data.x + exitTip * 1200, 0, data.z);
      dummy.scale.set(62, Math.max(2, h * (1 - exitTip * 0.6)), 62);
      dummy.rotation.set(0, 0, exitTip * -1.35 * (i % 2 ? 1 : 0.7));
      dummy.updateMatrix();
      columns.setMatrixAt(i, dummy.matrix);
      if (exitTip > 0 && data.matchQuote) {
        columns.setColorAt(i, tmpColor.set(0xb8f36b));
      } else if (sink > 0 || !data.matchQuote) {
        columns.setColorAt(i, tmpColor.set(0x3a4034));
      } else {
        columns.setColorAt(i, tmpColor.set(0xb8f36b));
      }
    }
    columns.instanceMatrix.needsUpdate = true;
    if (columns.instanceColor) columns.instanceColor.needsUpdate = true;
  } else {
    columnsGroup.visible = false;
  }

  /* 7a pipeline */
  stationGroup.visible = t >= 118 && t < 125;
  if (stationGroup.visible) {
    const u = clamp((t - 118.3) / 5.1);
    const packetScreenX = lerp(300, 1520, smooth(u));
    packets.forEach((packet, idx) => {
      const offset = idx * 210;
      let px = packetScreenX - offset;
      if (px < 280) px = 280 + (px - 280) * 0.2;
      packet.visible = idx === 0 || u > 0.2;
      packet.position.set(wx(px), wy(540 + Math.sin(px * 0.011) * 18), 120 + idx * 20);
      packet.scale.setScalar(1 + 0.18 * Math.sin(t * 6 + idx * 2));
    });
    stationMats.forEach((mat, idx) => {
      const sx = stationXs[idx];
      const active = packetScreenX >= sx - 24;
      const pulse = active ? 1 + 0.22 * Math.sin((t - 118) * 5 + idx) : 1;
      mat.color.set(active ? 0xb8f36b : 0x222820);
      mat.emissive.set(active ? 0x5a7a2a : 0x000000);
      stationGroup.children[idx].scale.setScalar(pulse);
    });
  }

  /* 7c shield */
  shieldGroup.visible = t >= 136.35 && t < 140.05;
  if (shieldGroup.visible) {
    const p = clamp((t - 136.35) / 0.85);
    const e = p < 0.8 ? easeOutBack(p / 0.8) : 1;
    shieldGroup.scale.setScalar(lerp(0.2, 1, e));
    shieldGroup.rotation.y = -0.55 + (t - 136.35) * 0.14;
    shieldGroup.rotation.x = 0.06;
    shieldGroup.position.y = wy(490 - 18 * easeOutCubic(p));
    const flash = clamp((t - 139.4) / 0.6);
    shieldMat.emissiveIntensity = 0.35 + flash * 1.2;
  }

  /* 8b slabs */
  slabRows.forEach((row, i) => {
    const start = 148 + i * 2;
    const local = t - start;
    const mesh = slabMeshes[i];
    if (local < 0 || t >= 158.0) {
      mesh.visible = false;
      return;
    }
    mesh.visible = true;
    const p = easeOutCubic(clamp(local / 0.42));
    mesh.position.set(0, wy(row.y) + (1 - p) * -520, 0);
    mesh.rotation.x = (1 - p) * 0.55;
    mesh.scale.setScalar(1);
  });

  /* 8c logo */
  logoGroup.visible = t >= 158 && t < 166;
  if (logoGroup.visible) {
    logoGroup.position.y = wy(520) + Math.sin((t - 158) * 1.1) * 6;
  }

  /* render */
  camera.updateMatrixWorld(true);
  renderer.render(scene, camera);
}

/* ------------------------------------------------------------------ */
/* Fonts, image fallbacks and boot                                     */
/* ------------------------------------------------------------------ */
function activateFallback(img) {
  const id = img.dataset.fallback;
  if (!id) return;
  const fallback = q(`#${id}`);
  if (fallback) fallback.style.display = "block";
}

async function loadImages() {
  const images = [...document.querySelectorAll("img")];
  await Promise.all(
    images.map(
      (img) =>
        new Promise((resolve) => {
          if (img.complete) resolve();
          else {
            img.addEventListener("load", resolve, { once: true });
            img.addEventListener("error", resolve, { once: true });
          }
        })
    )
  );
  for (const img of images) {
    if (!img.naturalWidth) {
      img.style.display = "none";
      activateFallback(img);
    }
  }
}

await document.fonts.ready;
await loadImages();

/* specific fallbacks if captures are missing */
const checkImg = (selector) => {
  const el = q(selector);
  return Boolean(el && el.naturalWidth);
};
if (!checkImg("#loadingShot")) {
  q("#loadingFallback").style.display = "block";
  if (q("#loadingShot")) q("#loadingShot").style.display = "none";
}
if (!checkImg("#lookupShot")) {
  lookupShot.style.display = "none";
}
if (!checkImg("#lookupShotFocus")) {
  lookupShotFocus.style.display = "none";
}
if (!checkImg("#homeDim")) {
  q("#homeDim").style.display = "none";
  g1aBack.style.background = "var(--bg)";
}
if (!checkImg("#homePlane2cImg")) {
  q("#homePlane2cImg").style.display = "none";
  q("#homePlane2c").style.background = "var(--bg)";
}
if (!checkImg("#phone1Img")) {
  q("#phone1Img").style.display = "none";
  phone1.style.background = "var(--bg)";
}
if (!checkImg("#reportPlaneImg")) {
  q("#reportPlaneImg").style.display = "none";
  reportPlane.style.background = "var(--bg)";
}
if (!checkImg("#cohortPanelImg")) {
  q("#cohortPanelImg").style.display = "none";
  cohortPanelFallback.style.display = "block";
}
if (!checkImg("#tileScroll")) {
  q("#tileScroll").style.display = "none";
  q("#tileFallback").style.display = "block";
}
if (!checkImg("#tile5aImg")) {
  q("#tile5aImg").style.display = "none";
  tile5aFallback.style.display = "block";
}

/* ------------------------------------------------------------------ */
/* Seek + idle float                                                   */
/* ------------------------------------------------------------------ */
function applyFloats(t) {
  for (const f of floaters) {
    if (!f.el) continue;
    f.el.style.translate = `0 ${Math.sin(t * f.speed + f.phase) * f.amp}px`;
  }
}

let currentTime = 0;
function setTime(time) {
  const t = clamp(time, 0, DURATION);
  currentTime = t;
  tl.time(t, true);
  applyFloats(t);
  renderThree(t);
  renderDynamic(t);
}

window.__setTime = setTime;
window.__film = { tl, setTime, duration: DURATION };
window.__ready = true;

/* In a normal browser, with ?play=1, play instead of waiting for the renderer. */
if (new URLSearchParams(location.search).has("play")) {
  tl.time(0);
  tl.play(0);
  renderer.setAnimationLoop(() => {
    applyFloats(tl.time());
    renderThree(tl.time());
    renderDynamic(tl.time());
  });
} else {
  setTime(0);
}
