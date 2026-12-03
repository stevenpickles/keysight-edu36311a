// Takes the README screenshot (docs/screenshot.png) against the simulated supply: outputs 1 and 2 on
// with simulated resistors, output 2 ramped so the charts have shape. Takes about a minute.
// Needs Edge or Chrome (or set BROWSER). Usage: node tests/screenshot.mjs [out.png]
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const UI = 'http://127.0.0.1:8399';
const app = spawn('python', [join(import.meta.dirname, 'fake_app.py')], { stdio: ['ignore', 'pipe', 'ignore'] });
await new Promise(r => app.stdout.once('data', r));
const post = async (path, body, port = 8399) => {
  const r = await fetch(`http://127.0.0.1:${port}${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const t = await r.text(); if (!r.ok) throw new Error(`${path}: ${r.status} ${t}`); return t;
};
const browser = [process.env.BROWSER,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe', `${process.env.LOCALAPPDATA}/Google/Chrome/Application/chrome.exe`,
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge'].filter(Boolean).find(existsSync);
if (!browser) { console.log('No Edge or Chrome found; set BROWSER.'); app.kill(); process.exit(2); }
const br = spawn(browser, ['--headless=new', '--disable-gpu', '--mute-audio',
  '--remote-debugging-port=9335', `--user-data-dir=${mkdtempSync(join(tmpdir(), 'edge-'))}`, '--window-size=1560,1200', 'about:blank'], { stdio: 'ignore' });
try {
  await post('', { load: [2.2, 47, 0] }, 8398);  // a 2.2 ohm and a 47 ohm resistor on outputs 1 and 2
  await sleep(1500);
  await post('/api/set', { ch: 1, values: { v: 3.3, i: 2 }, live: false });
  await post('/api/set', { ch: 2, values: { v: 5, i: 0.5 }, live: false });
  await post('/api/set', { ch: 3, values: { v: 12, i: 0.1 }, live: false });
  await post('/api/output', { ch: 1, on: true });
  await post('/api/output', { ch: 2, on: true });
  await post('/api/job/start', { kind: 'ramp', ch: 2, key: 'v', to: 12, seconds: 35, end: 'hold', live: true });
  let pages = [];
  for (let i = 0; i < 120 && !pages.some(t => t.type === 'page'); i++) { try { pages = await (await fetch('http://127.0.0.1:9335/json')).json(); } catch {} await sleep(250); }
  const ws = new WebSocket(pages.find(t => t.type === 'page').webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
  let id = 0; const wait = new Map();
  const cmd = (method, params = {}) => new Promise(r => { const n = ++id; wait.set(n, r); ws.send(JSON.stringify({ id: n, method, params })); });
  ws.onmessage = m => { const j = JSON.parse(m.data); if (j.id) wait.get(j.id)(j.result); };
  const ev = async e => (await cmd('Runtime.evaluate', { expression: e, awaitPromise: true, returnByValue: true })).result.value;
  await cmd('Page.enable'); await cmd('Page.bringToFront'); await cmd('Emulation.setFocusEmulationEnabled', { enabled: true });
  await cmd('Emulation.setDeviceMetricsOverride', { width: 1560, height: 1200, deviceScaleFactor: 1, mobile: false });
  await cmd('Page.navigate', { url: UI + '/' });
  await sleep(3000);
  await ev(`(() => { const s = document.getElementById('span'); s.value = '60'; s.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  await sleep(50000);
  await ev(`document.getElementById('job').style.display = 'none'`); await sleep(300);
  const h = await ev(`Math.ceil(Math.max(...[...document.querySelectorAll('.chart svg')].map(s => s.getBoundingClientRect().bottom)) + scrollY + 14)`);
  const shot = await cmd('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width: 1560, height: h, scale: 1 }, captureBeyondViewport: true });
  writeFileSync(process.argv[2] ?? join(import.meta.dirname, '..', 'docs', 'screenshot.png'), Buffer.from(shot.data, 'base64'));
  console.log('saved', process.argv[2] ?? 'docs/screenshot.png');
} finally { br.kill(); app.kill(); }
process.exit(0);
