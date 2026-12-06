// Browser test of the page against the simulated supply. Needs Edge or Chrome (or set BROWSER to
// a Chromium-based browser's executable). Usage: node tests/ui_test.mjs [screenshot.png]
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const UI = 'http://127.0.0.1:8399', CTL = 'http://127.0.0.1:8398';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const app = spawn('python', [join(import.meta.dirname, 'fake_app.py')], { stdio: ['ignore', 'pipe', 'ignore'] });
await new Promise(r => app.stdout.once('data', r));
const candidates = [process.env.BROWSER,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe', `${process.env.LOCALAPPDATA}/Google/Chrome/Application/chrome.exe`,
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge'].filter(Boolean);
const browser = candidates.find(existsSync);
if (!browser) { console.log('No Edge or Chrome found; set BROWSER.'); app.kill(); process.exit(2); }
console.log('Browser:', browser);
const edge = spawn(browser, ['--headless=new', '--disable-gpu', '--mute-audio',  // the page beeps on alerts
  '--remote-debugging-port=9333', `--user-data-dir=${mkdtempSync(join(tmpdir(), 'edge-'))}`, '--window-size=1160,1400', 'about:blank'], { stdio: 'ignore' });
let pages = [];
for (let i = 0; i < 120 && !pages.some(t => t.type === 'page'); i++) {  // up to 30 s for the browser to start
  try { pages = await (await fetch('http://127.0.0.1:9333/json')).json(); } catch {} await sleep(250);
}
if (!pages.some(t => t.type === 'page')) { console.log('The browser did not start in 30 s'); edge.kill(); app.kill(); process.exit(2); }
const ws = new WebSocket(pages.find(t => t.type === 'page').webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
let id = 0; const wait = new Map(), errors = [], dialogs = [];
const cmd = (method, params = {}) => new Promise((r, no) => { const n = ++id; wait.set(n, r);
  setTimeout(() => no(new Error(`${method} got no answer in 15 s`)), 15000); ws.send(JSON.stringify({ id: n, method, params })); });
ws.onmessage = m => { const j = JSON.parse(m.data);
  if (j.id) wait.get(j.id)(j.result);
  else if (j.method === 'Runtime.exceptionThrown') errors.push(j.params.exceptionDetails.exception?.description);
  else if (j.method === 'Page.javascriptDialogOpening') { dialogs.push(j.params.message); cmd('Page.handleJavaScriptDialog', { accept: true }); } };
const ev = async e => { const r = await cmd('Runtime.evaluate', { expression: e, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception.description); return r.result.value; };
const fake = o => fetch(CTL, { method: 'POST', body: JSON.stringify(o) });
const msg = () => ev('document.getElementById("msg").textContent');
const click = sel => ev(`document.querySelector(${JSON.stringify(sel)}).click()`);
const type = (sel, v) => ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.value = ${JSON.stringify(v)}; i.dispatchEvent(new Event('input', {bubbles: true})); })()`);
const text = sel => ev(`document.querySelector(${JSON.stringify(sel)}).textContent`);
const card = n => `#channels > :nth-child(${n})`;
const rect = sel => ev(`(() => { const r = document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect();
  return { x: r.x, y: r.y, w: r.width, h: r.height }; })()`);
// Press and hold a button for `ms`, with the mouse or a finger, then let go.
const holdLog = [];
async function hold(sel, ms = 1300, touch = false) {
  const q = JSON.stringify(sel), dis = () => ev(`document.querySelector(${q}).disabled`);
  // A press on a disabled button (the page busy with the last action) does nothing: wait until it can act.
  const waited = await dis() && !(await until(async () => !(await dis()), 5000));
  await ev(`document.querySelector(${q}).scrollIntoView({ block: 'center' })`);
  const r = await rect(sel), x = r.x + r.w / 2, y = r.y + r.h / 2;
  const flips = []; let stop = false;
  const watch = (async () => { while (!stop) { if (await dis()) flips.push(Date.now()); await sleep(50); } })();
  if (touch) {
    await cmd('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
    await sleep(ms);
    await cmd('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  } else {
    await cmd('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
    await sleep(ms);
    await cmd('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
  }
  stop = true; await watch;
  holdLog.push({ sel, stillDisabled: waited, disabledDuring: flips.length });
}
// Mouse down only (no release), and the release on its own.
async function mouseAt(sel, type) { await ev(`document.querySelector(${JSON.stringify(sel)}).scrollIntoView({ block: "center" })`); const r = await rect(sel);
  await cmd('Input.dispatchMouseEvent', { type, x: r.x + r.w / 2, y: r.y + r.h / 2, button: 'left', buttons: type === 'mousePressed' ? 1 : 0, clickCount: 1 }); }
const press = sel => mouseAt(sel, 'mousePressed'), release = sel => mouseAt(sel, 'mouseReleased');
const holdOn = (n, ms, touch) => hold(`${card(n)} [data-s=on]`, ms, touch);
const holdApply = n => hold(`${card(n)} [data-s=apply]`);
let failed = 0;
function check(name, ok, detail = '') { console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : ' :: ' + detail}`); if (!ok) failed++; }
async function until(fn, ms = 6000) { const end = Date.now() + ms; let v; while (Date.now() < end) { if (v = await fn()) return v; await sleep(200); } return v; }

try {
  await cmd('Page.enable'); await cmd('Runtime.enable');
  // A headless browser can treat the page as hidden and pause frames, and touch input waits for a frame.
  await cmd('Page.bringToFront'); await cmd('Emulation.setFocusEmulationEnabled', { enabled: true });
  await cmd('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 1 });
  await cmd('Page.navigate', { url: UI + '/' });
  check('three output cards', await until(() => ev('document.querySelectorAll(".card").length === 3')));
  check('no alert bar before any alert', await ev('getComputedStyle(document.getElementById("alert")).display === "none"'));
  check('version shown', /^v\d+\.\d+\.\d+$/.test(await text('#version')), await text('#version'));
  const hintSeen = () => ev(`getComputedStyle(document.querySelector('${card(1)} [data-hint=v]')).display !== 'none'`);
  const cardH = () => ev(`document.querySelector('${card(1)}').getBoundingClientRect().height`);
  const h0 = await cardH(), hidden0 = !(await hintSeen());
  await ev(`document.getElementById('v1').focus()`);
  check('range hint only while editing, card keeps its size', hidden0 && await hintSeen() && await cardH() === h0, `${h0} -> ${await cardH()}`);
  await ev(`document.getElementById('v1').blur()`);
  check('no power-up warning when it is RST', await ev('getComputedStyle(document.getElementById("ponwarn")).display === "none"'));
  await fake({ pon: 'RCL3' });  // seen at the next connect
  await fake({ drop_on: 'OUTP? (@1:3);:VOLT? (@1:3);:CURR? (@1:3);:VOLT:PROT:TRIP? (@1:3);:CURR:PROT:TRIP? (@1:3);:STAT:QUES:INST:ISUM1:COND?;:STAT:QUES:INST:ISUM2:COND?;:STAT:QUES:INST:ISUM3:COND?;:OUTP:TRAC?' });
  check('power-up warning shown', await until(async () => (await ev('getComputedStyle(document.getElementById("ponwarn")).display !== "none"')) && /3/.test(await text('#pon')), 8000));
  await click('#ponok');
  check('power-up state acknowledged', await until(async () => await ev('getComputedStyle(document.getElementById("ponwarn")).display === "none"'), 8000));
  await fake({ pon: 'RCL5' });  // a different saved state: the warning must come back
  await fake({ drop_on: 'OUTP? (@1:3);:VOLT? (@1:3);:CURR? (@1:3);:VOLT:PROT:TRIP? (@1:3);:CURR:PROT:TRIP? (@1:3);:STAT:QUES:INST:ISUM1:COND?;:STAT:QUES:INST:ISUM2:COND?;:STAT:QUES:INST:ISUM3:COND?;:OUTP:TRAC?' });
  check('warning returns when the setting changes', await until(async () => (await ev('getComputedStyle(document.getElementById("ponwarn")).display !== "none"')) && /5/.test(await text('#pon')), 8000));
  await click('#ponfix');
  check('reset defaults at power-up', await until(async () => await ev('getComputedStyle(document.getElementById("ponwarn")).display === "none"'), 8000));
  await fake({ errors: ['-113,"Undefined header"'] });
  check('supply error listed, not alarmed', await until(async () => /reported an error: -113/.test(await text('#events')), 6000)
    && await ev('getComputedStyle(document.getElementById("alert")).display === "none"'));
  check('Ioskeley Mono loaded', await ev('document.fonts.check(\'16px "Ioskeley Mono"\')'));

  // Protection fields, applied with the Apply button.
  await ev(`document.querySelectorAll('${card(1)} details').forEach(d => d.open = true)`);
  await type('#ovp1', '5.5'); await type('#ocp_delay1', '200ms'); await type('#fall1', '2');
  await click('#ocp1'); await ev(`document.querySelector('#ocp1').dispatchEvent(new Event('change'))`);
  await click(`${card(1)} [data-b=apply]`);
  check('protection fields apply', /read back/.test(await until(msg)), await msg());
  check('protection shown', await until(async () => (await text(`${card(1)} [data-f=ovp]`)) === '5.50 V'
    && (await text(`${card(1)} [data-f=ocp]`)) === 'On'), await text(`${card(1)} [data-f=ovp]`));

  // My limits plus over-voltage limit.
  await type('#capv1', '5'); await click(`${card(1)} [data-b=caps]`);
  // Output 1 is set to 5.05 V: the limit is saved anyway, and the page says so until the setting is lowered.
  check('limit below the setting says so', /set to 5.05 V, above the 5 V limit you just saved/.test(await until(async () => /limit/.test(await msg()) && msg())), await msg());
  check('OVP set to 5.25 V', await until(async () => (await text(`${card(1)} [data-f=ovp]`)) === '5.25 V'), await text(`${card(1)} [data-f=ovp]`));
  check('card warns the setting is above the limit', /5\.05 V is above my 5 V limit/.test(await text(`${card(1)} [data-f=capwarn]`)), await text(`${card(1)} [data-f=capwarn]`));
  check('voltage field holds the limit', (await ev('document.getElementById("v1").value')) === '5.000' && await ev('document.getElementById("v1").classList.contains("dirty")'));
  await click(`${card(1)} [data-b=apply]`);
  check('lowering the setting clears the warning', await until(async () => (await text(`${card(1)} [data-f=capwarn]`)) === ''), await text(`${card(1)} [data-f=capwarn]`));
  // That Apply must finish (the button is disabled while busy) before the next one, or the click is lost.
  await until(async () => /read back/.test(await msg()) && !(await ev('busy')));
  await type('#v1', '5.2'); await click(`${card(1)} [data-b=apply]`);
  check('limit refuses 5.2 V', /above your 5 V limit/.test(await until(async () => /limit/.test(await msg()) && msg())), await msg());
  // A limit so far below the 5 V setting that its over-voltage limit (3.2 V) would be below it too:
  // saved and reported as usual, and the over-voltage limit is left as it was.
  await until(async () => !(await ev('busy')));
  await type('#capv1', '3'); await click(`${card(1)} [data-b=caps]`);
  const low = await until(async () => /3 V limit you just saved/.test(await msg()) && msg());
  check('far-below limit is reported, not an error', /over-voltage limit wasn't changed, as 3\.2 V would be below the present 5 V/.test(low)
    && !(await ev('notice?.bad')), low);
  check('far-below limit fills the voltage field', (await ev('document.getElementById("v1").value')) === '3.000');
  check('over-voltage limit unchanged', (await text(`${card(1)} [data-f=ovp]`)) === '5.25 V', await text(`${card(1)} [data-f=ovp]`));
  await until(async () => !(await ev('busy')));
  await type('#capv1', '5'); await click(`${card(1)} [data-b=caps]`);
  await until(async () => /Limits saved/.test(await msg()) && !(await ev('busy')));

  // Output on: watts, mode badge, CC alert, totals.
  await type('#v1', '4'); await click(`${card(1)} [data-b=apply]`); await until(async () => /read back/.test(await msg()));
  await click(`${card(1)} [data-b=toggle]`);  // hidden while off: a click must not turn it on
  await sleep(600);
  check('a click cannot turn an output on', (await text(`${card(1)} .status`)).includes('Off'), await text(`${card(1)} .status`));
  await holdOn(1, 400); await sleep(600);
  check('letting go early does nothing', (await text(`${card(1)} .status`)).includes('Off'), await text(`${card(1)} .status`));
  await holdOn(1);
  check('output on, CV badge', await until(async () => (await text(`${card(1)} .status`)).includes('ON') && (await text(`${card(1)} .mode`)) === 'CV'));
  check('watts line', /W$/.test((await text(`${card(1)} .meas`)).trim()));
  await fake({ modes: [1, null, null] });
  check('CC alert banner', /current limit/.test(await until(async () => (await ev('getComputedStyle(document.getElementById("alert")).display !== "none"')) && text('#alerttext'))));
  await click('#alertok');
  check('Dismiss hides the alert bar', await until(() => ev('getComputedStyle(document.getElementById("alert")).display === "none"')));
  check('CC badge', (await text(`${card(1)} .mode`)) === 'CC');
  check('range shown while on', await until(async () => /to/.test(await text(`${card(1)} [data-f=vr]`))));
  await fake({ modes: [null, null, null] }); await click('#alertok');

  // Trip: label, alert, clear.
  await fake({ trip: [1, 0, 0] });
  check('TRIPPED label', await until(async () => (await text(`${card(1)} .status`)).includes('TRIPPED')));
  check('trip alert', /tripped/.test(await until(async () => (await ev('getComputedStyle(document.getElementById("alert")).display !== "none"')) && text('#alerttext'))));
  await click(`${card(1)} [data-b=clear]`);
  check('clear trip', /cleared/.test(await until(async () => /trip/.test(await msg()) && msg(), 9000)), await msg());
  check('alert list has entries', (await ev('document.querySelectorAll("#events li").length')) >= 2);
  await click('#reset'); check('totals reset', await until(async () => /Totals reset/.test(await msg())));

  // Presets.
  await ev(`document.getElementById('pname').value = 'bench'`); await click('#psave');
  check('preset saved', await until(async () => /Preset saved/.test(await msg())));
  await type('#v2', '3'); await click(`${card(2)} [data-b=apply]`); await until(async () => /read back/.test(await msg()));
  await click('#papply');
  check('preset applied', await until(async () => /Preset applied/.test(await msg())), await msg());
  check('preset restored output 2', await until(async () => (await ev('document.getElementById("v2").value')) === '24.000'));

  // Saved sequences.
  const setStep = (k, v) => ev(`(() => { const x = document.querySelector('#steps > :last-child [data-k=${k}]'); x.value = ${JSON.stringify(v)}; })()`);
  await setStep('ch', '2'); await setStep('v', '2.5'); await setStep('on', '1'); await setStep('wait', '0.5');
  await click('#addstep'); await setStep('ch', '2'); await setStep('on', '0'); await setStep('wait', '0');
  await ev(`document.getElementById('send').value = 'off'; document.getElementById('sname').value = 'blink'`); await click('#ssave');
  check('sequence saved', await until(async () => /Sequence saved/.test(await msg())), await msg());
  await ev(`document.getElementById('steps').replaceChildren()`); await click('#sload');
  check('sequence loaded', (await ev('document.querySelectorAll("#steps > div").length')) === 2 && (await ev('document.getElementById("send").value')) === 'off');
  await click('#sgo');
  check('sequence runs to the end', /finished; outputs off/.test(await until(async () => /finished/.test(await text('#jobtext')) && text('#jobtext'), 10000)), await text('#jobtext'));

  // Tracking, beeper, front panel.
  await click('#track'); check('tracking on', await until(async () => (await text('#idn')).includes('tracking on')), await msg());
  await click('#track'); await until(async () => !(await text('#idn')).includes('tracking on'));
  await click('#ploc'); check('front panel local', await until(async () => /Local/.test(await text('#paneltext'))));
  await click('#prwl'); check('front panel lock asks first', await until(async () => /Locked/.test(await text('#paneltext'))) && dialogs.some(d => /Lock every/.test(d)));
  await click('#prem'); check('front panel remote', await until(async () => /Remote/.test(await text('#paneltext'))));

  // Pending label: shown at once, then replaced by the confirmed state; cleared on refusal.
  await fake({ delay: { 'OUTP ON,(@1)': 1.5 } });
  await holdOn(1); await sleep(300);
  check('pending label while switching', (await text(`${card(1)} [data-s=on] .label`)) === 'Turning on…',
    await text(`${card(1)} [data-s=on] .label`));
  check('confirmed after', await until(async () => (await text(`${card(1)} [data-b=toggle]`)) === 'Turn off output 1'));
  await fake({ delay: {} });
  await ev(`document.querySelectorAll('${card(2)} details').forEach(d => d.open = true)`);
  await type('#capv2', '1'); await click('#covp2'); await click(`${card(2)} [data-b=caps]`);
  await until(async () => /Limits for output 2/.test(await msg()));
  await holdOn(2, 1300, true);  // by touch
  check('refused switch explains', /above your 1 V limit/.test(await until(async () => /limit/.test(await msg()) && msg())), await msg());
  check('label restored after refusal', (await text(`${card(2)} [data-s=on] .label`)) === 'Hold to turn on output 2',
    await text(`${card(2)} [data-s=on] .label`));
  await type('#capv2', ''); await click(`${card(2)} [data-b=caps]`); await until(async () => /Limits for output 2/.test(await msg()));

  // Response time: click to confirmed state on the page.
  const t0 = Date.now(); await holdOn(3);
  await until(async () => (await text(`${card(3)} .status`)).includes('ON'), 3000);
  const ms = Date.now() - t0; check(`switch shows on the page in ${ms} ms`, ms < 1500, ms);
  await click(`${card(3)} [data-b=toggle]`); await until(async () => (await text(`${card(3)} .status`)).includes('Off'));

  // The page keeps updating while an action is pending. Clear-trip waits out a turn-on delay
  // without holding the supply, so the supply can still be read meanwhile.
  await fake({ rise: [4, 0, 0], trip: [1, 0, 0] });
  await until(async () => (await text(`${card(1)} .status`)).includes('TRIPPED'));
  click(`${card(1)} [data-b=clear]`);  // not awaited: about 4 s
  await sleep(600); await fake({ on: [0, 0, 1] });
  check('updates while an action is pending', await until(async () => (await text(`${card(3)} .status`)).includes('ON'), 2500),
    await text(`${card(3)} .status`));
  await until(async () => /cleared/.test(await msg()), 9000);
  await fake({ rise: [0, 0, 0], on: [0, 0, 0] });
  await until(async () => (await text(`${card(3)} .status`)).includes('Off'));

  // Live change: Apply (or Enter) only points at the hold button, which shows what will change.
  await holdOn(1); await until(async () => (await text(`${card(1)} .status`)).includes('ON'));
  const before = dialogs.length;
  await type('#v1', '3.5');
  check('live change listed by the hold button', (await text(`${card(1)} [data-f=changes]`)) === 'Will set voltage 3.5 V',
    await text(`${card(1)} [data-f=changes]`));
  await ev(`document.getElementById('v1').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))`);
  check('Enter on a live output does not send', /press and hold/.test(await msg()) && (await ev('document.getElementById("v1").classList.contains("dirty")')),
    await msg());
  await holdApply(1);
  check('holding applies live', await until(async () => /read back/.test(await msg())) && dialogs.length === before, await msg());
  await type('#v1', '3.6');
  await until(async () => !(await ev(`document.querySelector('${card(1)} [data-s=apply]').disabled`)), 5000);
  await ev(`document.querySelector('${card(1)} [data-s=apply]').focus()`);
  await cmd('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  await sleep(1100);
  await cmd('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  check('holding Enter applies', await until(async () => /read back/.test(await msg()) && (await ev('document.getElementById("v1").value')) === '3.600'),
    await msg());
  await press(`${card(1)} [data-b=toggle]`);
  check('turn off acts on mouse down', await until(async () => (await text(`${card(1)} .status`)).includes('Off'), 3000), await text(`${card(1)} .status`));
  await release(`${card(1)} [data-b=toggle]`); await sleep(500);
  check('letting go after turning off does nothing more', (await text(`${card(1)} .status`)).includes('Off'), await text(`${card(1)} .status`));
  const items = async () => ev('[...document.querySelectorAll("#events li")].map(li => li.lastChild.textContent)');
  check('alerts list shows output 1 turned on and off', await until(async () => {
    const l = await items(); return l[0] === 'Output 1 turned off' && l.includes('Output 1 turned on'); }), JSON.stringify((await items()).slice(0, 4)));
  check('on/off entries raise no banner', !/turned/.test(await text('#alerttext')), await text('#alerttext'));

  // A preset called "constructor" is new, not a replacement.
  const d0 = dialogs.length;
  await ev(`document.getElementById('pname').value = 'constructor'`); await click('#psave');
  check('preset "constructor" saves without a replace prompt', await until(async () => /Preset saved/.test(await msg())) && dialogs.length === d0,
    dialogs.slice(d0).join(' | '));

  // Messages expire.
  await sleep(6500);
  check('success message expires', (await msg()) === '', await msg());

  // All off.
  await holdOn(3); await until(async () => (await text(`${card(3)} .status`)).includes('ON'));
  await press('#alloff'); check('ALL OFF acts on mouse down', await until(async () => /All outputs are off/.test(await msg())), await msg());
  await release('#alloff');

  // Pause for the front panel, then resume.
  await until(async () => !(await ev('document.getElementById("pause").disabled')));
  await click('#pause');
  check('pause shows paused', await until(async () => (await text('#pause')) === 'Resume watching'
    && (await text(`${card(1)} .status`)).includes('Paused') && /Paused/.test(await msg())), `${await text('#pause')} / ${await msg()}`);
  await sleep(3500);  // past the age at which the page would otherwise say "not responding"
  check('stays paused, not "not responding"', (await text(`${card(1)} .status`)).includes('Paused') && !/not respond|too old/i.test(await msg()), await msg());
  await click('#pause');
  check('resume watches again', await until(async () => (await text('#pause')) === 'Pause for front panel'
    && (await text(`${card(1)} .status`)).includes('Off'), 8000), `${await text('#pause')} / ${await text(`${card(1)} .status`)}`);
  if (process.argv[2]) { await ev('document.querySelectorAll("details").forEach(d => d.open = true)'); await sleep(1200);
    const s = await cmd('Page.captureScreenshot', { captureBeyondViewport: true }); writeFileSync(process.argv[2], Buffer.from(s.data, 'base64')); }

  // Paused with every output off: still a reminder (one may be switched on at the front panel),
  // after the interval, shortened here.
  await ev('remindMs = 1500'); await click('#alertok');
  await until(async () => !(await ev('document.getElementById("pause").disabled'))); await click('#pause');
  await until(async () => (await text('#pause')) === 'Resume watching');
  check('reminder while paused with every output off', /Still paused for the front panel \(an output may/.test(await until(async () =>
    !(await ev('document.getElementById("alert").hidden')) && text('#alerttext'), 6000)), await text('#alerttext'));
  await click('#alertok'); await click('#pause');
  await until(async () => (await text('#pause')) === 'Pause for front panel');

  // Paused with an output on: the reminder names it.
  await holdOn(1); await until(async () => (await text(`${card(1)} .status`)).includes('ON'));
  await click('#alertok');
  await until(async () => !(await ev('document.getElementById("pause").disabled'))); await click('#pause');
  await until(async () => (await text('#pause')) === 'Resume watching');
  check('no reminder at once', await ev('document.getElementById("alert").hidden'));
  check('reminder while paused with an output on', /Still paused.*output 1 was on/.test(await until(async () =>
    !(await ev('document.getElementById("alert").hidden')) && text('#alerttext'), 6000)), await text('#alerttext'));
  await click('#alertok'); await click('#pause');
  await until(async () => (await text('#pause')) === 'Pause for front panel');

  // Stop server, last: the simulated supply's app ends with it. With an output on, the page offers ALL OFF first.
  check('Stop server shown on this computer', !(await ev('document.getElementById("serverpanel").hidden')));
  const ds = dialogs.length, exited = new Promise(r => app.once('exit', code => r(code)));
  await click('#stopserver');
  check('Stop server warns that output 1 is on', await until(async () => dialogs.slice(ds).some(d => /Output 1 is on/.test(d))),
    dialogs.slice(ds).join(' | '));
  check('page says the server is stopped', await until(async () => /server is stopped/.test(await msg()), 10000), await msg());
  check('server process exits cleanly', await Promise.race([exited, sleep(10000).then(() => 'still running')]) === 0);
  check('no script errors', errors.length === 0, JSON.stringify(errors));
} catch (e) { check('test run', false, e.stack); }
finally { ws.close(); edge.kill(); app.kill(); }
if (failed) console.log('holds on a disabled button: ' + JSON.stringify(holdLog.filter(h => h.stillDisabled || h.disabledDuring)));
console.log(failed ? `${failed} FAILED` : 'ALL PASSED');
process.exit(failed ? 1 : 0);
