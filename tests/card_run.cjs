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

  // ---------- 문항 카드 ----------
  const call = async (name, args) => { const r = await s.ask('tools/call', { name, arguments: args }); assert(!r.isError, JSON.stringify(r)); return r; };
  const form = (await s.ask('tools/list', {})).tools.find(t => t.name === 'answers');
  const html2 = (await s.ask('resources/read', { uri: form._meta.ui.resourceUri })).contents[0].text;
  const show = async theme => { const r = await call('answers', { job_id: 'J1' }); await page.evaluate(([h, r, t]) => window.show(h, r, t), [html2, r, theme]); await f.locator('#form').waitFor(); };
  await page.evaluate(() => { window.refuse = false; });
  await page.setViewportSize({ width: 640, height: 900 });
  await call('profile', { action: 'save', cards: [{ title: '묶음 메뉴', actions: '사장님과 묶음 메뉴를 만들었다', result: '하루 평균 23잔 판매', share: '같이', scene: '비 오는 날 손님이 줄었다' }] });
  await call('profile', { action: 'confirm', ids: ['E1'], user_reply: '맞아요' });
  await call('add_job', { company: '가온식품', title: '마케팅 신입 </script><b>', posting: '마케팅 신입', questions: [{ prompt: '성과를 낸 경험을 써 주세요. (300자)' }, { prompt: '지원 동기를 써 주세요.\n최대 100byte' }, { prompt: '자유롭게 써 주세요.' }] });
  const box = n => f.getByRole('textbox', { name: new RegExp('^' + n + '\\.') }), section = n => f.locator('section').nth(n - 1);
  const message = () => page.evaluate(() => window.log.filter(m => m.method === 'ui/message').at(-1)?.params.content[0].text);
  await show('light'); await shot('5_문항_빈칸');
  assert(await f.getByRole('button', { name: '1번 저장' }).isDisabled());
  await f.locator('#go').click(); await has('채팅으로 보냈어요');
  assert.equal(await message(), '가온식품 자소서(J1)를 이 문항으로 써 주세요.');

  const first = '사장님과 함께 묶음 메뉴를 만들어 하루 평균 23잔을 팔았습니다.';
  await call('check_draft', { job_id: 'J1', paragraphs: [{ question: 1, n: 1, text: first, cards: ['E1'] }, { question: 1, n: 2, text: '비 오는 날 손님이 줄어 따뜻한 음료끼리 묶었습니다.', cards: ['E1'] }] });
  await show('light');
  assert.equal(await box(1).inputValue(), first + '\n비 오는 날 손님이 줄어 따뜻한 음료끼리 묶었습니다.');
  assert((await section(1).innerText()).includes('필수 검사 통과'));
  await box(1).fill(first + '\n\n매출은 50% 늘었습니다.');                    // 카드에 없는 숫자
  await f.getByRole('button', { name: '1번 저장' }).click(); await has('1번을 저장했어요');
  assert((await section(1).innerText()).includes('경험 카드나 회사 자료에 없는 숫자 "50%"'));
  const now = () => JSON.parse(fs.readFileSync(path.join(home, 'data.json'), 'utf8')).jobs.J1.drafts;
  assert.deepEqual(now()['1'].map(p => p.cards), [['E1'], ['E1']]);
  await box(2).fill('가'.repeat(49) + 'ab'); assert((await section(2).innerText()).includes('100 / 100바이트'));
  await box(2).fill('가'.repeat(49) + 'ab😀'); assert((await section(2).innerText()).includes('102 / 100바이트 · 2 초과'));
  await box(3).fill('직접 쓴 <b>글</b>입니다. 120명을 만났습니다.');
  await shot('6_문항_초과');
  await f.getByRole('button', { name: '3번 복사' }).click(); await has('3번을 복사했어요');
  await page.evaluate(() => { const t = document.createElement('textarea'); t.id = 'paste'; document.body.append(t); t.focus(); });
  await page.keyboard.press(process.platform === 'darwin' ? 'Meta+V' : 'Control+V');
  assert.equal(await page.locator('#paste').inputValue(), '직접 쓴 <b>글</b>입니다. 120명을 만났습니다.'); await page.evaluate(() => document.getElementById('paste').remove());
  await f.locator('#go').click(); await has('채팅으로 보냈어요');                 // 저장 안 한 칸은 저장하고 보낸다
  assert((await message()).includes('2, 3번을 고쳤어요')); assert.equal(now()['3'][0].text, '직접 쓴 <b>글</b>입니다. 120명을 만났습니다.');
  assert((await section(3).innerText()).includes('근거 확인 전'));
  await box(1).fill('카드에서 고치는 중');                                       // 그사이 AI가 바꾼 글을 덮어쓰지 않는다
  await call('check_draft', { job_id: 'J1', replace_questions: [1], paragraphs: [{ question: 1, n: 1, text: first, cards: ['E1'] }] });
  await f.getByRole('button', { name: '1번 저장' }).click(); await has('그사이 글이 바뀌었어요');
  assert.equal(await box(1).inputValue(), '카드에서 고치는 중'); assert.equal(now()['1'][0].text, first);
  await page.setViewportSize({ width: 340, height: 900 }); await show('dark'); await shot('7_문항_좁고어두운화면');
  assert(await f.locator('body').evaluate(b => b.scrollWidth <= innerWidth), '가로로 넘침');
  assert.deepEqual(errors, []);
  await browser.close(); s.stop(); fs.rmSync(home, { recursive: true });
  console.log('카드 시험 통과');
})().catch(e => { console.error(e); process.exit(1); });
