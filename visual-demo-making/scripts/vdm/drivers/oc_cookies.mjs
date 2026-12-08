// Print the user's Chrome cookies for the given domains as JSON on stdout (consumed in memory by chrome_login.py).
// Never write this output to disk or logs. Uses the explicit logged-in Browser Bridge profile.
const arg = (k) => { const i = process.argv.indexOf('--' + k); return i > 0 ? process.argv[i + 1] : undefined; };
const profile = arg('profile'), session = arg('session'), domains = (arg('domains') || '').split(',').filter(Boolean);
if (!profile || !session || !domains.length) { console.error('need --profile --session --domains'); process.exit(2); }
const { execSync } = await import('child_process');
const root = execSync('npm root -g').toString().trim() + '/@jackwener/opencli/dist/src/browser/page.js';
const { Page } = await import(root);
const p = new Page(session, undefined, profile, 'background');
const out = [];
for (const d of domains) out.push(...await p.getCookies({ domain: d }));
let ua = null;
try { ua = await p.evaluate('navigator.userAgent'); } catch {}
process.stdout.write(JSON.stringify({ cookies: out, userAgent: ua }));
process.exit(0);
