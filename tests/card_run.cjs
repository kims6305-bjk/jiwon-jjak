// 체크 카드를 실제 서버와 이어 눌러 본다. Claude Desktop처럼 격리된 iframe과 기본 보안 규칙을 쓴다.
// 실행: NODE_PATH=<playwright가 있는 node_modules> node tests/card_run.cjs <화면 저장 폴더>
const { spawn } = require('child_process');
const fs = require('fs'), os = require('os'), path = require('path'), assert = require('assert');
const { chromium } = require('playwright');
const out = process.argv[2], home = fs.mkdtempSync(path.join(os.tmpdir(), 'jm-'));

function server() {
  const p = spawn('uv', ['run', 'jiwon-jjak'], { env: { ...process.env, JIWONJJAK_HOME: home, JIWONJJAK_NO_OPEN: '1' }, stdio: ['pipe', 'pipe', 'ignore'] });
  const wait = new Map(); let id = 0, buf = '';
  p.stdout.on('data', d => { buf += d; const lines = buf.split('\n'); buf = lines.pop(); for (const l of lines) if (l.trim()) { const m = JSON.parse(l); wait.get(m.id)?.(m); } });
  const send = m => p.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...m }) + '\n');
  const ask = (method, params) => new Promise(ok => { const n = ++id; wait.set(n, m => ok(m.result ?? { isError: true, content: [{ type: 'text', text: JSON.stringify(m.error) }] })); send({ id: n, method, params }); });
  return { ask, send, stop: () => p.kill() };
}

const CSP = `default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'none'`;
const HOST = `<body style="margin:0"><script>
window.log = [];
window.show = (html, result, theme) => {
  document.querySelector('iframe')?.remove(); window.log = [];
  const f = document.createElement('iframe'); f.setAttribute('sandbox', 'allow-scripts'); f.style = 'width:100%;border:0;height:10px';
  window.onmessage = async e => {
    const m = e.data; if (e.source !== f.contentWindow) return; window.log.push(m);
    const say = r => f.contentWindow.postMessage({ jsonrpc: '2.0', ...r }, '*');
    if (m.method === 'ui/initialize') say({ id: m.id, result: { protocolVersion: '2026-01-26', hostCapabilities: { serverTools: {} }, hostInfo: { name: 'test', version: '1' }, hostContext: { theme } } });
    if (m.method === 'ui/notifications/initialized') { say({ method: 'ui/notifications/tool-input', params: { arguments: {} } }); say({ method: 'ui/notifications/tool-result', params: result }); }
    if (m.method === 'ui/notifications/size-changed') f.style.height = m.params.height + 'px';
    if (m.method === 'tools/call') say({ id: m.id, result: await window.callTool(m.params) });
    if (m.method === 'ui/message') say(window.refuse ? { id: m.id, error: { code: -32000, message: 'denied' } } : { id: m.id, result: {} });
  };
  f.srcdoc = html.replace('<head>', ${JSON.stringify(`<head><meta http-equiv="Content-Security-Policy" content="${CSP}">`)}); document.body.append(f);
};
</script></body>`;

(async () => {
  const s = server();
  await s.ask('initialize', { protocolVersion: '2025-06-18', clientInfo: { name: 'test', version: '1' }, capabilities: { extensions: { 'io.modelcontextprotocol/ui': { mimeTypes: ['text/html;profile=mcp-app'] } } } });
  s.send({ method: 'notifications/initialized' });
  const tool = (await s.ask('tools/list', {})).tools.find(t => t.name === 'set_conditions');
  const html = (await s.ask('resources/read', { uri: tool._meta.ui.resourceUri })).contents[0].text;
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 640, height: 900 } });
  const errors = []; page.on('pageerror', e => errors.push(String(e))); page.on('console', m => m.type() === 'error' && errors.push(m.text()));
  await page.exposeFunction('callTool', p => s.ask('tools/call', p));
  await page.setContent(HOST);
  const f = page.frameLocator('iframe'), note = f.locator('#note');
  const open = async (theme, args = {}) => { const r = await s.ask('tools/call', { name: 'set_conditions', arguments: args }); await page.evaluate(([h, r, t]) => window.show(h, r, t), [html, r, theme]); };
  const shot = n => page.screenshot({ path: path.join(out, n + '.png'), fullPage: true });
  const has = async t => { await note.filter({ hasText: t }).waitFor({ timeout: 8000 }); };

  await open('light'); await f.locator('#form').waitFor();
  await f.getByRole('button').click(); await has('신입인지 경력인지');
  await f.getByLabel('경력', { exact: true }).check();
  await f.locator('#role').fill('회계 <b>"결산"</b>');
  await f.locator('#total_years').fill('3'); await f.locator('#role_years').fill('5');
  await f.getByRole('button').click(); await has('총 경력보다 길어요');
  await f.locator('#total_years').fill('99'); await f.getByRole('button').click(); await has('사이의 숫자');
  await f.locator('#total_years').fill('5'); await f.locator('#total_months').fill('8');
  await f.getByLabel('서울', { exact: true }).check(); await f.getByLabel('경기', { exact: true }).check();
  await f.getByLabel('상장', { exact: true }).check(); await f.getByLabel(/기존 자소서/).check();
  await shot('1_경력');
  await f.getByRole('button').click(); await has('저장함: 경력');
  await shot('2_저장');
  const saved = JSON.parse(fs.readFileSync(path.join(home, 'data.json'), 'utf8')).conditions;
  assert.deepEqual(saved, { kind: '경력', role: '회계 <b>"결산"</b>', total_months: 68, role_months: 60, regions: ['서울', '경기'], sizes: [], listed: '상장', avoid: '' });
  const said = await page.evaluate(() => window.log.find(m => m.method === 'ui/message').params.content[0].text);
  assert(said.includes('저장했어요') && said.includes('경력기술서가 있어요'), said);

  await open('dark'); await f.locator('#form').waitFor();   // 다시 열면 전에 고른 값이 채워진다
  assert.equal(await f.locator('#total_months').inputValue(), '8'); assert(await f.getByLabel('경기', { exact: true }).isChecked());
  await f.getByLabel('신입', { exact: true }).check(); assert(!(await f.locator('#total_years').isVisible()));
  await shot('3_신입_어두운화면');
  await page.evaluate(() => { window.refuse = true; });
  await f.getByRole('button').click(); await has('저장했어');  // 앱이 메시지를 막아도 다음 할 일을 알려준다
  await page.setViewportSize({ width: 340, height: 900 });
  await open('light'); await f.locator('#form').waitFor(); await shot('4_좁은화면');
  assert(await f.locator('body').evaluate(b => b.scrollWidth <= innerWidth), '가로로 넘침');
  await open('light', { conditions: { kind: '신입', role: '마케팅' } }); await has('저장함: 신입');  // AI가 바로 저장하면 결과만 보인다
  assert(!(await f.locator('#form').isVisible()));
  assert.deepEqual(errors, []);
  await browser.close(); s.stop(); fs.rmSync(home, { recursive: true });
  console.log('카드 시험 통과');
})().catch(e => { console.error(e); process.exit(1); });
