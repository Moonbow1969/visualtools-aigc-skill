// OpenCLI bridge for visual-demo-making: one long-lived process per recording.
// stdin: JSON lines {id, op, ...}; stdout: JSON lines {id, ok, result|error}. Capture loop runs concurrently.
// Uses the logged-in Browser Bridge profile given by --profile (required) and a named --session.
import fs from 'fs';
import readline from 'readline';
import { execSync } from 'child_process';

const arg = (k, d) => { const i = process.argv.indexOf('--' + k); return i > 0 ? process.argv[i + 1] : d; };
const profile = arg('profile'), session = arg('session'), framesDir = arg('frames'), quality = +arg('quality', 88);
if (!profile || !session || !framesDir) { console.error('need --profile --session --frames'); process.exit(2); }
const root = execSync('npm root -g').toString().trim() + '/@jackwener/opencli/dist/src/browser/page.js';
const { Page } = await import(root);
const p = new Page(session, undefined, profile, arg('window', 'background'));

let capturing = false, frames = [], capLoop = null;
// Mutex: Page.captureScreenshot temporarily changes the device-scale mapping, so an Input.* event that lands
// during a screenshot gets halved coordinates at dpr 2 (measured 2026-11-07: mouseReleased 554,216 -> 277,107).
// Input and screenshots must never overlap.
let gate = Promise.resolve();
const exclusive = (fn) => { const run = gate.then(fn, fn); gate = run.catch(() => {}); return run; };
async function loop() {
  while (capturing) {
    const t1 = Date.now();
    try {
      const r = await exclusive(() => p.cdp('Page.captureScreenshot', { format: 'jpeg', quality }));
      const t2 = Date.now();
      const name = String(frames.length).padStart(6, '0') + '.jpg';
      fs.writeFileSync(`${framesDir}/${name}`, Buffer.from(r.data ?? r, 'base64'));
      frames.push({ t: (t1 + t2) / 2000, f: name });   // midpoint of request ≈ capture moment
    } catch (e) { await new Promise((ok) => setTimeout(ok, 50)); }
  }
}
const ops = {
  async goto(m) { await p.goto(m.url); return true; },
  async eval(m) { return await p.evaluate(m.js); },
  async cdp(m) { return m.method.startsWith('Input.') ? await exclusive(() => p.cdp(m.method, m.params || {})) : await p.cdp(m.method, m.params || {}); },
  async capture_start() { capturing = true; capLoop = loop(); return true; },
  async capture_stop() { capturing = false; await capLoop; fs.writeFileSync(`${framesDir}/../frames.jsonl`, frames.map((f) => JSON.stringify(f)).join('\n') + '\n'); return frames.length; },
  async quit() { setTimeout(() => process.exit(0), 50); return true; },
};
const rl = readline.createInterface({ input: process.stdin });
rl.on('line', async (line) => {
  let m; try { m = JSON.parse(line); } catch { return; }
  try { const result = await ops[m.op](m); process.stdout.write(JSON.stringify({ id: m.id, ok: true, result }) + '\n'); }
  catch (e) { process.stdout.write(JSON.stringify({ id: m.id, ok: false, error: String(e && e.message || e) }) + '\n'); }
});
process.stdout.write(JSON.stringify({ id: 0, ok: true, result: 'ready' }) + '\n');
