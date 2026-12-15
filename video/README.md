# Rigzy demo video

The 2:46, 1920×1080, 30 fps demo film for Rigzy, rendered from live data and the deployed app.

**The rendered file is silent.** The voiceover and the 120 BPM music track are added separately, in the editor or with `ffmpeg`:

```bash
ffmpeg -i video/out/rigzy-demo-1080p.mp4 -i voiceover.wav -i music.wav \
  -filter_complex "[2:a]volume=0.18[m];[1:a][m]amix=inputs=2:duration=first[a]" \
  -map 0:v -map "[a]" -c:v copy -c:a aac -b:a 192k \
  -shortest video/out/rigzy-demo-final.mp4
```

## How it renders

Everything runs in GitHub Actions on the `demo-video` branch, so nothing has to build on the phone:

1. `video/capture.mjs` visits `https://rigzy.vercel.app` with Playwright and captures the real screens (home, focused mint field, BONK report, BONK findings, the real "Price change, 1 hour · unavailable" tile, the real cohort panel of `2eqF…ETCH`, the honest not-observed page and the real loading state).
2. `video/film.js` places those captures on 3D planes and animates them with GSAP against a 120 BPM grid, alongside Three.js objects (coin tower, torus, magnifier, gyroscope, 398 orbit nodes, bars, drawdown ribbon, clock, cracked zero, launch columns, pipeline, shield and the 3D three-bar logo).
3. `video/render.mjs` seeks the timeline frame by frame in headless Chromium and captures every frame as a JPEG.
4. `ffmpeg` encodes H.264 to `video/out/rigzy-demo-1080p.mp4` and builds `video/out/contact-sheet.jpg`.

The workflow uploads both files as the `rigzy-demo-video` artifact and commits them back to `demo-video` (the MP4 is left as an artifact if it is over 90 MB).

## Beat map

| # | Scene | Time | Bars |
|---|---|---|---|
| 1 | Cold open: the copycats | 0:00–0:12 | 6 |
| 2 | Who it's for | 0:12–0:26 | 7 |
| 3 | Live lookup: paste, click, result | 0:26–0:58 | 16 |
| 4 | Measured, not assumed | 0:58–1:18 | 10 |
| 5 | The honest gap (music drop) | 1:18–1:34 | 8 |
| 6 | Compared at the same age | 1:34–1:58 | 12 |
| 7 | How it's built | 1:58–2:20 | 11 |
| 8 | Close + end card | 2:20–2:46 | 13 |

## What is on screen (all real)

- The 12 `POPPY` mints are the distinct mints from `data/phase1/candidates.csv` and `research/PHASE_1_COHORT_VALIDATION.md` (copycat snapshot, age `0.00d`).
- The BONK report: **398 known pools**, canonical pool `raydium · STABLE (USDC)`, launched **2023-01-05 08:16 UTC**, age **1440d 11h**, volume decay **0.16×** (`$991.8K` day 1, `$162.9K` day 7), max drawdown **−80.0%**, time to peak **43m** (`2585s`), and the real `Price change, 1 hour · unavailable — API coverage missing — the series is empty` tile.
- The 25.5% non-launch rate and the 12-mint copycat snapshot are from `research/PHASE_1_COHORT_VALIDATION.md` §3.
- The cohort panel is the real **`2eqFvLZTCUNxNPSKVdcpjFPuudvP44fHSQVJHyVgETCH`** report: **8 of 20** measured peers needed, **48** launches in the matched group, level **MONTH**, age **1-3d**, status **INSUFFICIENT_SAMPLE** (no percentile published).
- **387 tests passing** is from `samples/m8-production-report.md` (`pytest -q`, 387 passed).
- Every app screen is a Playwright capture of `rigzy.vercel.app`, which shows the CoinGecko attribution on the deployed site. The film also carries `Powered by CoinGecko API` in the report shot, the tests shot and the end card.

## Run locally

```bash
cd video
npm install
npx playwright install chromium
RIGZY_URL=https://rigzy.vercel.app node capture.mjs
(cd video && python3 -m http.server 4173 &)   # from the repo root
node render.mjs
```

Open `index.html?play=1` in a browser to watch it play in real time. Frame-by-frame rendering expects a headless Chromium with WebGL (SwiftShader in Actions). `FROM` and `TO` seconds can be passed to `render.mjs` (or as workflow inputs) to render a section while iterating.
