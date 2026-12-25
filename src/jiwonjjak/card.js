// 앱과 주고받는 부분(MCP Apps). 카드마다 result(r)을 만들고 connect()를 부른다
const $ = id => document.getElementById(id), waiting = new Map();
let nextId = 1;
const post = m => parent.postMessage({jsonrpc: '2.0', ...m}, '*');
const ask = (method, params) => new Promise((ok, no) => { const id = nextId++; waiting.set(id, [ok, no]); post({id, method, params}); });
const note = (text, bad) => { $('note').textContent = text; $('note').className = bad ? 'bad' : ''; };
const textOf = r => ((r && r.content) || []).map(c => c.text || '').join('\n');
const values = r => { const t = textOf(r), i = t.indexOf('\n현재값: '); return i < 0 ? null : JSON.parse(t.slice(i + 6)); };
const el = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

// 이용자가 누른 것을 채팅으로 알린다. 앱이 막으면 직접 말할 문장을 보여준다
async function tell(text) {
  try {
    const r = await ask('ui/message', {role: 'user', content: [{type: 'text', text}]});
    if (r && r.isError) throw new Error();
    note('채팅으로 보냈어요.');
  } catch { note(`채팅에 이렇게 말해 주세요: "${text}"`); }
}

// 위쪽 초록 띠: 다섯 단계 가운데 지금 어디인지와 제목. 끝난 단계인지는 카드가 알 수 없어 표시하지 않는다
const steps = now => $('form').prepend(el('div', {className: 'hero'}, el('ol', {id: 'steps'}, ...['조건', '경험', '공고', '자소서', '면접'].map((x, i) => {
  const li = el('li', {textContent: `${i + 1} ${x}`});
  if (i === now) li.setAttribute('aria-current', 'step');
  return li;
})), ...$('form').querySelectorAll('h1,.lead')));

function theme(c) {
  if (!c) return;
  if (c.theme) document.documentElement.style.colorScheme = c.theme;
  for (const [k, v] of Object.entries((c.styles && c.styles.variables) || {})) if (v) document.documentElement.style.setProperty(k, v);
}

addEventListener('message', e => {
  const m = e.data;
  if (e.source !== parent || !m || m.jsonrpc !== '2.0') return;
  if (!m.method) {
    const w = waiting.get(m.id);
    waiting.delete(m.id);
    if (w) m.error ? w[1](new Error(m.error.message)) : w[0](m.result);
  } else if (m.method === 'ui/notifications/tool-result') result(m.params);
  else if (m.method === 'ui/notifications/host-context-changed') theme(m.params);
  else if (m.method === 'ui/notifications/tool-cancelled') note('취소됐어요.');
  else if (m.id !== undefined) post(m.method === 'ping' || m.method === 'ui/resource-teardown' ? {id: m.id, result: {}} : {id: m.id, error: {code: -32601, message: 'not supported'}});
});

const connect = () => ask('ui/initialize', {protocolVersion: '2026-01-26', appInfo: {name: 'jiwon-jjak', version: '1'}, clientInfo: {name: 'jiwon-jjak', version: '1'}, appCapabilities: {availableDisplayModes: ['inline']}, capabilities: {}}).then(r => {
  theme(r && r.hostContext);
  post({method: 'ui/notifications/initialized', params: {}});
  new ResizeObserver(() => post({method: 'ui/notifications/size-changed', params: {width: document.documentElement.scrollWidth, height: Math.ceil(document.body.getBoundingClientRect().height)}})).observe(document.body);
}).catch(() => note('카드를 열지 못했어요. 채팅으로 말해 주세요.', true));
