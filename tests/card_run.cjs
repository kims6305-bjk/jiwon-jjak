// 체크 카드를 실제 서버와 이어 눌러 본다. Claude Desktop처럼 격리된 iframe과 기본 보안 규칙을 쓴다.
// 실행: NODE_PATH=<playwright가 있는 node_modules> node tests/card_run.cjs <화면 저장 폴더>
const { spawn } = require('child_process');
const fs = require('fs'), os = require('os'), path = require('path'), assert = require('assert');
const { chromium } = require('playwright');
const out = process.argv[2], home = fs.mkdtempSync(path.join(os.tmpdir(), 'jm-'));

function server() {
  const p = spawn('uv', ['run', 'jiwon-jjak'], { env: { ...process.env, JIWONJJAK_HOME: home, JIWONJJAK_NO_OPEN: '1' }, stdio: ['pipe', 'pipe', 'ignore'] });
  const wait = new Map(); let id = 0, buf = '';
  let ended = false; p.on('exit', c => { if (!ended) { console.error('서버가 꺼졌다', c); process.exit(1); } });  // 조용히 통과로 끝나지 않게
  p.stdout.on('data', d => { buf += d; const lines = buf.split('\n'); buf = lines.pop(); for (const l of lines) if (l.trim()) { const m = JSON.parse(l); wait.get(m.id)?.(m); } });
  const send = m => p.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...m }) + '\n');
  const ask = (method, params) => new Promise(ok => { const n = ++id; wait.set(n, m => ok(m.result ?? { isError: true, content: [{ type: 'text', text: JSON.stringify(m.error) }] })); send({ id: n, method, params }); });
  return { ask, send, stop: () => { ended = true; p.kill(); } };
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
    if (m.method === 'ui/open-link') say(window.refuse ? { id: m.id, error: { code: -32000, message: 'denied' } } : { id: m.id, result: {} });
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
  const shot = async n => { await page.waitForFunction(() => parseInt(document.querySelector('iframe').style.height) > 40); return page.screenshot({ path: path.join(out, n + '.png'), fullPage: true }); };
  const has = async t => { await note.filter({ hasText: t }).waitFor({ timeout: 8000 }); };

  await open('light'); await f.locator('#form').waitFor();
  await f.locator('#save').click(); await has('신입인지 경력인지');
  await f.getByLabel('경력', { exact: true }).check();
  await f.locator('#role').fill('회계 <b>"결산"</b>');
  await f.locator('#total_years').fill('3'); await f.locator('#role_years').fill('5');
  await f.locator('#save').click(); await has('총 경력보다 길어요');
  await f.locator('#total_years').fill('99'); await f.locator('#save').click(); await has('사이의 숫자');
  await f.locator('#total_years').fill('5'); await f.locator('#total_months').fill('8');
  await f.getByLabel('서울', { exact: true }).check(); await f.getByLabel('경기', { exact: true }).check();
  await f.getByLabel('상장', { exact: true }).check(); await f.getByLabel('정규직', { exact: true }).check(); await f.getByLabel(/기존 자소서/).check();
  await shot('1_경력');
  // 기간으로 계산하기: core.worked_months와 같은 값(겹친 달 한 번, 쉰 달 빼기)
  await f.getByText('총 경력을 모르면').click(); await f.locator('#total_years').waitFor({ state: 'hidden', timeout: 8000 }); // 두 번 묻지 않는다
  await f.locator('#from1').fill('2020.01'); await f.locator('#to1').fill('2019.12'); await f.locator('#sum.bad', { hasText: '2020.01처럼 적어 주세요' }).waitFor();
  await f.locator('#save').click(); await has('2020.01처럼'); assert(!fs.existsSync(path.join(home, 'data.json')));  // 틀린 기간을 두고 옛 값으로 저장하지 않는다
  await f.locator('#from1').fill('2020.01.15'); await f.locator('#to1').fill('2020-12-31');
  await f.locator('#addjob').click(); await f.locator('#from2').fill('2020.07'); await f.locator('#to2').fill('2021년 6월'); await f.getByLabel('희망 직무였어요').nth(1).uncheck();
  await f.locator('#addjob').click(); await f.locator('#from3').fill('2022.1'); await f.locator('#to3').fill('2022.03');
  await f.getByText('총 경력 1년 9개월 · 희망 직무 1년 3개월').waitFor(); await shot('1b_기간계산');
  assert.deepEqual(await Promise.all(['total_years', 'total_months', 'role_years', 'role_months'].map(k => f.locator('#' + k).inputValue())), ['1', '9', '1', '3']);
  await f.getByLabel('재직 중').nth(2).check(); const y = new Date(); await f.getByText(`총 경력 ${Math.floor((18 + (y.getFullYear() - 2022) * 12 + y.getMonth() + 1) / 12)}년 ${(18 + (y.getFullYear() - 2022) * 12 + y.getMonth() + 1) % 12}개월`).waitFor();
  await f.getByText('총 경력을 모르면').click();
  await f.locator('#total_years').fill('5'); await f.locator('#total_months').fill('8'); await f.locator('#role_years').fill('5'); await f.locator('#role_months').fill('0');
  await f.locator('#save').click(); await has('저장함: 경력');
  await shot('2_저장');
  const saved = JSON.parse(fs.readFileSync(path.join(home, 'data.json'), 'utf8')).conditions;
  assert.deepEqual(saved, { kind: '경력', role: '회계 <b>"결산"</b>', total_months: 68, role_months: 60, regions: ['서울', '경기'], sizes: [], listed: '상장', types: ['정규직'], avoid: '' });
  const said = await page.evaluate(() => window.log.find(m => m.method === 'ui/message').params.content[0].text);
  assert(said.includes('저장했어요') && said.includes('경력기술서가 있어요'), said);

  await open('dark'); await f.locator('#form').waitFor();   // 다시 열면 전에 고른 값이 채워진다
  assert.equal(await f.locator('#total_months').inputValue(), '8'); assert(await f.getByLabel('경기', { exact: true }).isChecked());
  await f.getByLabel('신입', { exact: true }).check(); await f.locator('#total_years').waitFor({ state: 'hidden', timeout: 8000 });
  await shot('3_신입_어두운화면');
  await page.evaluate(() => { window.refuse = true; });
  await f.locator('#save').click(); await has('저장했어');  // 앱이 메시지를 막아도 다음 할 일을 알려준다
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
  const box = n => f.getByRole('textbox', { name: new RegExp('^' + n + '\\.') }), section = n => f.locator('#items section').nth(n - 1);
  const message = () => page.evaluate(() => window.log.filter(m => m.method === 'ui/message').at(-1)?.params.content[0].text);
  await show('light'); await shot('5_문항_빈칸');
  assert.equal(new Set(await f.locator('#steps li').evaluateAll(x => x.map(e => e.getBoundingClientRect().top))).size, 1);
  assert(await f.getByRole('button', { name: '1번 저장' }).isDisabled());
  await f.locator('#go').click(); await has('채팅으로 보냈어요');
  assert.equal(await message(), '가온식품 자소서(J1)를 이 문항으로 써 주세요.');

  const first = '사장님과 함께 묶음 메뉴를 만들어 하루 평균 23잔을 팔았습니다.';
  await call('company', { job_id: 'J1', values_reply: '없음' });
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

  // 단계 누르기: 쓰던 글을 저장하고 채팅으로 부탁한다
  await page.setViewportSize({ width: 640, height: 900 }); await show('light');
  await box(3).fill('옮겨 가기 전에 쓴 글'); await f.getByRole('button', { name: '면접 단계로 가기' }).click(); await has('채팅으로 보냈어요');
  assert.equal(await message(), '면접 준비를 하고 싶어요.'); assert.equal(now()['3'][0].text, '옮겨 가기 전에 쓴 글');
  assert.equal(await f.getByRole('button', { name: '자소서 단계로 가기' }).count(), 0);
  // 본인 작성 공고: 고르기 전에는 못 넘어가고, 고르면 단추가 바뀐다
  const J1 = html2, look = async (id, theme) => { const r = await call('answers', { job_id: id }); await page.evaluate(([h, r, t]) => window.show(h, r, t), [J1, r, theme]); await f.locator('#form').waitFor(); };
  await call('add_job', { company: '라온유통', title: '회계 경력', posting: '결산 담당\n지원서는 본인이 직접 작성해야 하며, 허위면 취소됩니다.', questions: [{ prompt: '지원 동기 (500자)' }] });
  await look('J2', 'light'); assert(await f.locator('#go').isDisabled()); assert((await f.locator('#rule').innerText()).includes('본인이 직접 작성해야 하며')); await shot('7b_작성조건');
  await f.getByRole('button', { name: '뼈대만 받기' }).click(); await f.locator('#go', { hasText: '뼈대와 질문 받기' }).waitFor();
  await f.locator('#go').click(); await has('채팅으로 보냈어요'); assert((await message()).includes('글은 제가 쓸게요'));
  await f.getByRole('button', { name: '초안 받기' }).click(); await f.locator('#go', { hasText: '써 달라고 하기' }).waitFor();
  assert.equal(JSON.parse(fs.readFileSync(path.join(home, 'data.json'), 'utf8')).jobs.J2.choice, '초안');
  await call('add_job', { company: '나래물산', title: '회계', posting: '생성형 AI를 활용한 작성은 불이익이 있을 수 있습니다', questions: [{ prompt: '지원 동기 (500자)' }] });
  await look('J3', 'dark'); assert.equal(await f.getByRole('button', { name: '초안 받기' }).count(), 0); assert((await f.locator('#go').innerText()).includes('뼈대와 질문')); await shot('7c_AI금지');

  // ---------- 경험 카드 ----------
  const read = () => JSON.parse(fs.readFileSync(path.join(home, 'data.json'), 'utf8'));
  const view = async (name, args, theme) => { const t = (await s.ask('tools/list', {})).tools.find(t => t.name === name); const h = (await s.ask('resources/read', { uri: t._meta.ui.resourceUri })).contents[0].text;
    const r = await call(name, args); await page.evaluate(([h, r, t]) => window.show(h, r, t), [h, r, theme]); await f.locator('#form').waitFor(); };
  const item = n => f.locator('article').nth(n - 1), press = (n, name) => item(n).getByRole('button', { name: new RegExp(name + '$') }).click();
  const badge = async (n, t) => { await item(n).locator('.badge', { hasText: t }).waitFor({ timeout: 8000 }); };
  const wide = async () => { const w = await f.locator('body').evaluate(b => [b.scrollWidth, innerWidth]); assert(w[0] <= w[1], '가로로 넘침 ' + w); };
  await page.setViewportSize({ width: 680, height: 900 });
  await call('delete', { everything: true, user_reply: '네' });
  await call('set_conditions', { conditions: { kind: '경력', role: '회계', total_years: 5, total_months: 8, role_years: 5, regions: ['서울', '경기'], sizes: ['대기업'] } });
  await call('profile', { action: 'save', cards: [
    { title: '월 결산 일정 단축', org: '가온식품', period: '2023.01~2024.12', role: '결산 담당', share: '같이', actions: '전표 마감 순서를 표로 만들고 부서마다 마감일을 정했다', scene: '영업부 전표가 늘 늦었다. 재촉하는 대신 늦는 이유를 물어 양식을 줄였다', result: '결산이 9일에서 6일로 줄었다' },
    { title: '재고 실사 <b>차이</b> 정리', org: '가온식품', period: '2022.06', actions: '창고 3곳의 실사 차이를 품목별로 나눴다', result: '차이 품목 42개의 원인을 찾았다' },
    { title: '사내 동호회 총무', org: '가온식품', actions: '회비를 걷었다', share: '혼자', scene: '없음' }] });
  await view('experience_cards', {}, 'light');
  assert(await f.locator('#go').isDisabled()); assert((await item(2).innerText()).includes('재고 실사 <b>차이</b> 정리')); assert((await item(2).innerText()).includes('누가 했나요?'));
  await press(1, '맞아요'); await badge(1, '확인됨'); await press(3, '쓰지 마세요'); await badge(3, '쓰지 않음');
  await shot('8_경험');
  await press(2, '고칠게요'); await shot('9_경험_고치기'); assert(await f.locator('#go').isDisabled());   // 고치던 글을 두고 넘어가지 못한다
  await item(2).getByLabel('제목').fill(' '); await press(2, '저장하기'); await item(2).getByText('제목을 적어 주세요').waitFor();
  await item(2).getByLabel('제목').fill('재고 실사 차이 정리'); await item(2).getByLabel('같이 했어요').check();
  await item(2).getByLabel('막혔던 일').fill('창고마다 품목 이름이 달랐다. 담당자 010-1234-5678에게 물었다');
  await press(2, '저장하기'); await badge(2, '확인됨');
  let e2 = read().cards.E2; assert(e2.confirmed && e2.share === '같이' && !e2.scene.includes('1234-5678') && e2.actions.includes('창고 3곳') && e2.source === '대화', JSON.stringify(e2));
  assert.equal(read().cards.E3.unused, true); await press(3, '다시 넣기'); await badge(3, '확인됨'); await press(3, '쓰지 마세요'); await badge(3, '쓰지 않음');
  await call('profile', { action: 'save', cards: [{ id: 'E1', title: '월 결산 일정 단축', actions: '혼자 다 했다' }] });   // 보는 사이에 AI가 바꾼 내용은 확인되지 않는다
  await press(1, '고칠게요'); await press(1, '저장하기'); await item(1).getByText('그사이 내용이 바뀌었어요').waitFor(); await press(1, '취소');
  assert.equal(read().cards.E1.confirmed, false); assert.equal(read().cards.E1.actions, '혼자 다 했다');
  await f.locator('#go').click(); await has('채팅으로 보냈어요'); assert((await message()).includes('경험 카드를 확인했어요'));
  // 빠진 칸을 카드에서 바로 답한다. 적던 답을 두고 넘어가지 않는다
  await call('profile', { action: 'save', cards: [{ title: '전산 양식 정리', org: '가온식품', actions: '양식을 하나로 모았다' }] });
  await view('experience_cards', { ids: ['E2', 'E4'] }, 'light');
  const four = f.locator('article', { hasText: '전산 양식 정리' });
  await four.getByLabel('도왔어요').check(); await four.getByLabel('막혔던 일이 있었나요').fill('부서가 싫어해서 칸 하나만 더했다'); await four.getByLabel('결과를 숫자로').fill('입력이 30분에서 약 10분으로 줄었다'); await shot('9a_경험_숫자질문');
  await f.locator('#go').click(); await has('적던 카드를 먼저 저장해 주세요');
  await four.getByRole('button', { name: /맞아요$/ }).click(); await four.locator('.badge', { hasText: '확인됨' }).waitFor();
  assert.deepEqual([read().cards.E4.share, read().cards.E4.scene, read().cards.E4.actions, read().cards.E4.confirmed], ['보조', '부서가 싫어해서 칸 하나만 더했다', '양식을 하나로 모았다', true]);
  assert.equal(read().cards.E4.result, '입력이 30분에서 약 10분으로 줄었다'); assert.equal(await four.getByLabel('결과를 숫자로').count(), 0);
  assert.equal(await note.innerText(), ''); await shot('9b_경험_빠진칸'); await call('delete', { card_ids: ['E4'] });
  await page.setViewportSize({ width: 340, height: 900 }); await view('experience_cards', { ids: ['E1', 'E2'] }, 'dark'); await wide(); await shot('10_경험_좁고어두운화면');

  // ---------- 공고 카드 ----------
  const day = n => { const d = new Date(Date.now() + n * 864e5); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
  const job = (id, company, title, o) => [id, { id, company, title, exp: '', loc: '', end: '', url: 'https://example.com/' + id, duties: '', group: '', via: 'site', seen: day(0), body: '', note: '', body_exp: '', paste: id === 'A3', ...o }];
  fs.writeFileSync(path.join(home, '공고.json'), JSON.stringify({ sources: {}, rows: Object.fromEntries([
    job('A1', '(주)가람전자', '재무회계 담당자 경력 채용', { exp: '경력 3~7년', loc: '서울 강남구', end: day(2), group: '가람' }),
    job('A2', '나래물산', '[재무본부] 결산·연결회계 담당 (경력)', { exp: '경력', loc: '경기 성남시', end: day(20), group: '나래' }),
    job('A3', '다온솔루션', '회계팀 결산 담당', { exp: '경력 5년 이상', loc: '서울', end: '상시', url: 'https://example.com/list#A3' }),
    job('A4', '라온화학', '회계·세무 담당자', { exp: '경력 4년 이상', loc: '서울', end: day(0), group: '라온' })]) }));
  const picks = [{ id: 'A1', why: '월 결산을 9일에서 6일로 줄인 경험이 결산 업무와 맞아요.' }, { id: 'A2', why: '재고 실사 차이를 정리한 경험을 살릴 수 있어요.' }, { id: 'A3' }, { id: 'A4', why: '5년 회계 경력이 요건에 들어맞아요.' }];
  await page.setViewportSize({ width: 680, height: 900 });
  await view('job_cards', { picks }, 'light');
  assert(await f.locator('#go').isDisabled()); assert.equal(await f.locator('.group').count(), 1); assert((await item(4).innerText()).includes('연차 안 적힘'));
  assert((await item(1).innerText()).includes('2일 남음')); assert((await item(3).innerText()).includes('오늘 마감')); assert((await item(2).innerText()).includes('상시') && (await item(2).innerText()).split('규모 모름').length === 2);
  await item(1).getByRole('checkbox').check(); assert.equal((await f.locator('#go').boundingBox()).y, (await f.locator('#more').boundingBox()).y); assert.equal(await f.getByText('자동으로 못 가져와요').count(), 1); assert((await item(2).innerText()).includes('붙여넣어'));  // 고르기 전에 알린다
  await item(4).getByText('결산·연결회계').click(); await shot('11_공고');
  assert.equal(await f.locator('#go').innerText(), '고른 공고 2개로 준비하기');
  await item(2).getByRole('checkbox').check(); assert(await item(3).getByRole('checkbox').isDisabled()); await item(2).getByRole('checkbox').uncheck();
  await f.locator('#go').click(); await has('채팅으로 보냈어요'); assert((await message()).includes('(A1)') && (await message()).includes('(A2)') && !(await message()).includes('(A3)'));
  await item(2).getByRole('button').click(); await page.waitForFunction(() => window.log.some(m => m.method === 'ui/open-link' && m.params.url === 'https://example.com/list'));
  await page.evaluate(() => { window.refuse = true; }); await item(1).getByRole('button').click(); await has('https://example.com/A1');
  assert((await s.ask('tools/call', { name: 'job_cards', arguments: { picks: [{ id: 'A9' }] } })).isError);
  await page.setViewportSize({ width: 340, height: 900 }); await view('job_cards', { picks }, 'dark'); await item(1).getByRole('checkbox').check(); await wide(); await shot('12_공고_좁고어두운화면');

  // ---------- 면접 카드 ----------
  await page.evaluate(() => { window.refuse = false; }); await page.setViewportSize({ width: 680, height: 900 });
  await call('profile', { action: 'save', cards: [{ id: 'E1', title: '월 결산 일정 단축', org: '가온식품', share: '같이', actions: '팀장과 부서별 마감일을 정했다', scene: '영업부 전표가 늦었다', result: '결산이 9일에서 6일로 줄었다' }] });
  await call('profile', { action: 'confirm', ids: ['E1'], user_reply: '맞아요' });
  await call('add_job', { company: '가람전자', title: '재무회계 담당자', posting: '결산 담당', questions: [{ prompt: '개선 경험 (300자)' }] });
  await call('interview_prep', { job_id: 'J1', questions: [
    { text: '결산이 9일에서 6일로 줄었다고 했는데, 며칠째에 끝났는지는 어떻게 셌나요?', kind: '자소서', why: '숫자의 기준을 직접 아는지 봐요.', points: ['부서별 마감일을 정함', '영업부 전표가 늦었음'], cards: ['E1'] },
    { text: '팀장과 함께 한 일 가운데 본인이 맡은 부분은 어디까지였나요?', kind: '자소서', why: '같이 한 일에서 본인 몫을 확인해요.', cards: ['E1'] },
    { text: '결산 마감 직전에 큰 오류를 찾으면 무엇부터 하시겠어요?', kind: '직무', why: '자소서에 없는 내용이라 미리 떠올려 두면 좋아요.' }] });
  await view('interview_cards', { job_id: 'J1' }, 'light'); assert(await f.locator('#go').isDisabled());
  const say = n => f.locator('section').nth(n - 1), type = (n, t) => say(n).getByRole('textbox').fill(t);
  await type(1, '제가 혼자 9일에서 4일로 줄였습니다. <b>굵게</b>'); await say(1).getByRole('button').click(); await say(1).getByText('"4일"').waitFor(); await say(1).getByText('"혼자"').waitFor();
  await type(2, '부서별 마감일을 정하는 일을 맡았고, 팀장님과 함께 9일에서 6일로 줄였습니다.'); await say(2).getByRole('button').click(); await say(2).getByText('못 찾았어요').waitFor();
  await say(1).getByText('답에 넣을 재료 보기').click(); await say(1).getByText('영업부 전표가 늦었음').waitFor(); await shot('13_면접');
  await type(3, '원인을 먼저 봅니다.'); await f.locator('#go').click(); await has('채팅으로 보냈어요'); assert((await message()).includes('면접 답변(J1)'));
  assert.deepEqual(read().jobs.J1.interview.map(q => !!q.answer), [true, true, true]);
  await type(3, '저장 안 한 답'); await f.locator('#mock').click(); await page.waitForFunction(() => window.log.some(m => m.method === 'ui/message' && m.params.content[0].text.includes('모의면접'))); assert.equal(read().jobs.J1.interview[2].answer, '저장 안 한 답');
  await page.setViewportSize({ width: 340, height: 900 }); await view('interview_cards', { job_id: 'J1' }, 'dark'); await wide(); await shot('14_면접_좁고어두운화면');
  assert.deepEqual(errors, []);
  await browser.close(); s.stop(); fs.rmSync(home, { recursive: true });
  console.log('카드 시험 통과');
})().catch(e => { console.error(e); process.exit(1); });
