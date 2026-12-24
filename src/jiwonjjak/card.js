// 앱과 주고받는 부분(MCP Apps). 카드마다 result(r)을 만들고 connect()를 부른다
const $ = id => document.getElementById(id), waiting = new Map();
let nextId = 1;
const post = m => parent.postMessage({jsonrpc: '2.0', ...m}, '*');
const ask = (method, params) => new Promise((ok, no) => { const id = nextId++; waiting.set(id, [ok, no]); post({id, method, params}); });
const note = (text, bad) => { $('note').textContent = text; $('note').className = bad ? 'bad' : ''; };
const textOf = r => ((r && r.content) || []).map(c => c.text || '').join('\n');
const el = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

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
