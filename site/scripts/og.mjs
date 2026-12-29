// Render the 1200x630 Open Graph card to public/og.png with the Playwright browser.
// Run with `npm run og`; the PNG is committed as a designed asset. The marks are the
// pages of the recorded run at its last step.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const here = dirname(fileURLToPath(import.meta.url));
const font = (p) => readFileSync(join(here, "..", "node_modules", p)).toString("base64");
const serif = font("@fontsource/newsreader/files/newsreader-latin-600-normal.woff2");
const mono = font("@fontsource/ibm-plex-mono/files/ibm-plex-mono-latin-400-normal.woff2");
const trace = JSON.parse(readFileSync(join(here, "..", "public", "data", "trace-demo.json"), "utf8"));

const resident = new Set();
for (const step of trace.agents.main) {
  for (const id of step.in ?? []) resident.add(id);
  for (const id of step.out ?? []) resident.delete(id);
}
const people = [...new Set(trace.pages.map((p) => p.about).filter(Boolean))].sort();
const marks = trace.pages
  .filter((p) => p.by === "main" && p.kind !== "summary")
  .map((p) => {
    const on = resident.has(p.id);
    const x = 72 + (p.t / trace.agents.main.length) * 1050;
    return `<rect x="${x}" y="${people.indexOf(p.about) * 18}" width="${on ? 7 : 5}" height="13" rx="1" fill="${on ? "#B7642B" : "#CFC9BB"}"/>`;
  })
  .join("");

const html = `<!doctype html><html><head><style>
@font-face{font-family:S;src:url(data:font/woff2;base64,${serif})}
@font-face{font-family:M;src:url(data:font/woff2;base64,${mono})}
body{margin:0;width:1200px;height:630px;background:#FBFAF6;color:#1F2328;font-family:M;overflow:hidden}
.c{padding:56px 72px 36px}
.t{color:#91491A;letter-spacing:.12em;text-transform:uppercase;font-size:22px}
h1{font-family:S;font-weight:600;font-size:80px;line-height:1;margin:16px 0}
p{font-size:26px;color:#4A4F55;margin:0;line-height:1.4}
</style></head><body>
<div class="c"><div class="t">Meaning Budget Lab</div><h1>Chronos Memory Pager</h1>
<p>Fetch a memory when the agent is unsure, not at every step.</p></div>
<svg width="1200" height="230">${marks}</svg></body></html>`;

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1200, height: 630 } });
await page.setContent(html);
await page.evaluate(() => document.fonts.ready);
writeFileSync(join(here, "..", "public", "og.png"), await page.screenshot({ type: "png" }));
await browser.close();
console.log("wrote public/og.png");
