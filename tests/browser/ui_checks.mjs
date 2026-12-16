// Optional headless-browser checks for Drover's front end (static/v3.html).
//
// These cover what the Python unittest suite can't: DOM/PWA behaviour in a real browser — the empty state,
// the header status pill, the ••• Quick-panels popover, the settings sheet sections, and the Tools Run flow
// (including the cross-harness "heads up"). They are intentionally NOT part of `unittest discover`, so the
// pure-stdlib suite stays dependency-free; run them with tests/browser/run.sh.
//
// Self-contained: spins up its own server with a throwaway HOME (so it never touches your real token, config,
// or tools), on a free port, with a seeded runnable tool. Skips cleanly (exit 0) if Playwright isn't installed.

import net from 'net';
import fs from 'fs';
import os from 'os';
import path from 'path';
import { spawn } from 'child_process';
import { fileURLToPath } from 'url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');

// ---- locate Playwright (env override, local install, or a sibling repo); skip if none ----------------------
async function loadPlaywright() {
  const candidates = [
    process.env.PLAYWRIGHT_PATH,
    path.join(HERE, 'node_modules', 'playwright', 'index.mjs'),
    path.join(REPO, 'node_modules', 'playwright', 'index.mjs'),
  ].filter(Boolean);
  try {
    for (const dir of fs.readdirSync(path.resolve(REPO, '..'), { withFileTypes: true })) {
      if (dir.isDirectory()) candidates.push(path.resolve(REPO, '..', dir.name, 'node_modules', 'playwright', 'index.mjs'));
    }
  } catch { /* ignore */ }
  for (const c of candidates) {
    try { if (fs.existsSync(c)) return await import(c); } catch { /* keep trying */ }
  }
  return null;
}

function freePort() {
  return new Promise((res, rej) => {
    const s = net.createServer();
    s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); });
    s.on('error', rej);
  });
}

async function waitForServer(base, ms = 8000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try { await fetch(base + '/'); return true; } catch { await new Promise(r => setTimeout(r, 150)); }
  }
  return false;
}

// ---- tiny assert harness ---------------------------------------------------------------------------------
const results = [];
async function check(name, fn) {
  try { await fn(); results.push([true, name]); console.log('  PASS', name); }
  catch (e) { results.push([false, name]); console.log('  FAIL', name, '->', e.message); }
}
function assert(cond, msg) { if (!cond) throw new Error(msg || 'assertion failed'); }

// ---------------------------------------------------------------------------------------------------------
(async () => {
  const pw = await loadPlaywright();
  if (!pw) {
    console.log('SKIP: Playwright not found. Install it and set PLAYWRIGHT_PATH, or run `npm i playwright` in tests/browser.');
    process.exit(0);
  }

  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'hv-ui-'));
  const toolsFile = path.join(home, 'tools.json');
  fs.writeFileSync(toolsFile, JSON.stringify({ tools: [
    { id: 't1', name: 'Test tool', status: 'in_use', description: 'A seeded runnable tool.',
      command: '/foundry:research x', harness: 'codex' },
  ] }));

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const srv = spawn(path.join(REPO, '.venv', 'bin', 'python'), ['server.py'], {
    cwd: REPO,
    env: { ...process.env, HOME: home, HV_PORT: String(port), HV_TOOLS_FILE: toolsFile, HV_PUBLIC_HOST: '' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let srvlog = '';
  srv.stdout.on('data', d => { srvlog += d; });
  srv.stderr.on('data', d => { srvlog += d; });

  let browser;
  try {
    if (!await waitForServer(base)) throw new Error('server did not start\n' + srvlog);
    const token = fs.readFileSync(path.join(home, '.config', 'herdr-voice', 'token'), 'utf8').trim();

    browser = await pw.chromium.launch();
    const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const page = await ctx.newPage();
    const pageErrors = [];
    page.on('pageerror', e => pageErrors.push(e.message));
    await page.goto(`${base}/?k=${token}`, { waitUntil: 'networkidle' });
    await page.waitForTimeout(600);

    await check('page loads without JS errors', async () => {
      assert(pageErrors.length === 0, 'page errors: ' + pageErrors.join(' | '));
    });

    await check('empty state shows voice hint', async () => {
      const c = await page.evaluate(() => {
        const ex = document.querySelector('.exchange');
        if (!ex || ex.querySelector('.msg')) return 'NON_EMPTY';
        return getComputedStyle(ex, '::after').content;
      });
      assert(c === 'NON_EMPTY' || /orb|chat to type/i.test(c), 'voice hint not found: ' + c);
    });

    await check('header status reads "All clear"', async () => {
      const t = await page.textContent('#needsBtn');
      assert(/all clear/i.test(t), 'needs pill text: ' + t);
    });

    await check('empty state switches to chat hint', async () => {
      await page.click('text=Chat').catch(() => {});
      await page.waitForTimeout(300);
      const c = await page.evaluate(() => {
        const ex = document.querySelector('.exchange');
        if (!ex || ex.querySelector('.msg')) return 'NON_EMPTY';
        return getComputedStyle(ex, '::after').content;
      });
      assert(c === 'NON_EMPTY' || /type a message/i.test(c), 'chat hint not found: ' + c);
      await page.click('text=Voice').catch(() => {});
      await page.waitForTimeout(200);
    });

    await check('••• opens Quick panels popover (no Settings item)', async () => {
      await page.click('#v3menuBtn');
      await page.waitForTimeout(300);
      const info = await page.evaluate(() => ({
        open: document.body.classList.contains('v3menu'),
        tools: !!document.getElementById('toolsBtn'),
        ideas: !!document.getElementById('ideasBtn'),
        review: !!document.getElementById('reviewBtn'),
        settingsInMenu: !!document.getElementById('settingsBtn'),
        top: document.querySelector('.modes').getBoundingClientRect().top,
      }));
      assert(info.open, 'menu did not open');
      assert(info.tools && info.ideas && info.review, 'missing panel buttons');
      assert(!info.settingsInMenu, 'Settings should not be in the ••• menu');
      assert(info.top < 160, 'popover should drop from the top, got top=' + info.top);
    });

    await check('gear opens settings sheet with sections', async () => {
      await page.click('#gearBtn');
      await page.waitForTimeout(700);
      const txt = (await page.textContent('#sheet') || '').toLowerCase();
      assert(txt.includes('voice & speech'), 'missing Voice & speech section');
      assert(txt.includes('setup & configuration'), 'missing Setup & configuration section');
      await page.click('#sheetX').catch(() => {});
      await page.waitForTimeout(300);
    });

    await check('settings: fixed and suggested fields are dropdowns', async () => {
      await page.click('#gearBtn'); await page.waitForTimeout(700);
      const info = await page.evaluate(() => {
        const sel = k => document.querySelector(`.s-field[data-key="${k}"] select.s-val`);
        const w = sel('whisper_model'), a = sel('parent_agent');
        return {
          whisperOpts: w ? w.options.length : 0,
          whisperTypeOwn: !!(w && [...w.options].some(o => o.value === '__other__')),
          agentOpts: a ? a.options.length : 0,
        };
      });
      const sheetClose = () => page.click('#sheetX').catch(() => {});
      if (!(info.whisperOpts >= 4)) { await sheetClose(); throw new Error('whisper model should be a dropdown: ' + JSON.stringify(info)); }
      assert(!info.whisperTypeOwn, 'dropdowns should not offer typing: picks only');
      assert(info.agentOpts >= 4, 'default assistant should be a dropdown: ' + JSON.stringify(info));
      const acc = (await page.textContent('#settingsList') || '').toLowerCase();
      assert(acc.includes('cross-project access'), 'cross-project access section missing');
      await page.click('#sheetX').catch(() => {});
      await page.waitForTimeout(300);
    });

    await check('Tools panel lists the seeded tool with a Run button', async () => {
      await page.click('#v3menuBtn'); await page.waitForTimeout(250);
      await page.click('#toolsBtn'); await page.waitForTimeout(700);
      const has = await page.evaluate(() => !!document.querySelector('#toolsList [data-tool]'));
      assert(has, 'no Run button rendered');
    });

    await check('Run shows the cross-harness heads-up before sending', async () => {
      await page.evaluate(() => { window.S = window.S || {}; window.S.pane = 'w1:1'; });
      let msg = '';
      page.once('dialog', async d => { msg = d.message(); await d.dismiss(); });   // cancel: nothing sends
      await page.click('#toolsList [data-tool]');
      await page.waitForTimeout(800);
      assert(/codex/i.test(msg) && /claude/i.test(msg), 'heads-up not shown: ' + JSON.stringify(msg));
    });

    await browser.close(); browser = null;
  } catch (e) {
    console.log('ERROR', e.message);
    results.push([false, 'harness: ' + e.message]);
  } finally {
    if (browser) await browser.close().catch(() => {});
    srv.kill('SIGTERM');
    try { fs.rmSync(home, { recursive: true, force: true }); } catch { /* ignore */ }
  }

  const failed = results.filter(r => !r[0]).length;
  console.log(`\n${results.length - failed}/${results.length} browser checks passed`);
  process.exit(failed ? 1 : 0);
})();
