const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../src/yuguard/web/index.html'), 'utf8');

function harness() {
  const nodes = new Map(), alerts = [], requests = [], replies = [];
  function node(id = '') {
    const classes = new Set();
    return { id, value: '', textContent: '', hidden: false, disabled: false, dataset: {}, children: [],
      classList: { add: c => classes.add(c), toggle: (c, on) => on ? classes.add(c) : classes.delete(c) },
      addEventListener(type, fn) { this[type] = fn; }, setAttribute() {},
      replaceChildren(...children) { this.children = children; },
      closest() { return { children: [], insertBefore: a => alerts.push(a) }; },
      remove() { alerts.splice(alerts.indexOf(this), 1); } };
  }
  for (const match of html.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)) {
    const n = node(match[1]);
    n.value = /\bvalue="([^"]*)"/.exec(match[0])?.[1] || '';
    n.disabled = /\bdisabled\b/.test(match[0]);
    n.hidden = /\bhidden\b/.test(match[0]);
    nodes.set(n.id, n);
  }
  nodes.get('speaker').value = 'agent';
  let serial = 0;
  const document = { getElementById: id => nodes.get(id), createElement: () => node(),
    querySelector: () => alerts[0], querySelectorAll: selector => selector === '.alert.error' ? [...alerts] : [...nodes.values()] };
  vm.runInNewContext(/<script>([\s\S]*?)<\/script>/.exec(html)[1], {
    document, crypto: { randomUUID: () => `uuid-${++serial}` },
    fetch: async (url, options) => {
      if (url === '/readyz') return response({});
      requests.push({ url, ...options });
      if (!replies.length) throw Error('No queued response');
      const reply = replies.shift();
      return typeof reply === 'function' ? reply() : response(reply);
    }
  });
  return { nodes, requests, replies, click: id => nodes.get(id).click(),
    async init() { replies.push({ call_id: 'call-1', allowed: true, state: 'NEW' }); await this.click('init-session'); },
    async turn(data = {}) { nodes.get('utterance').value = 'Synthetic text'; replies.push(verdict(data)); await this.click('check-turn'); } };
}
function response(body, ok = true) { return { ok, status: ok ? 200 : 500, text: async () => JSON.stringify(body) }; }
function verdict(extra = {}) { return { decision: 'ALLOW', fsm_state: 'ACTIVE', violated_invariants: [], reasons: [], redacted_text: 'Safe text', policy_hash: 'policy', audit_hash: 'audit', audit_seq: 1, request_id: 'request', error: null, ...extra }; }
function deferred() { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; }

test('renders actual findings and submitted event id without interpreting HTML', async () => {
  const h = harness(); await h.init();
  await h.turn({ decision: 'BLOCK', violated_invariants: ['INV-01'], reasons: ['<unsafe>'] });
  assert.equal(h.nodes.get('event-id').textContent, JSON.parse(h.requests[1].body).event_id);
  assert.equal(h.nodes.get('violations-wrap').hidden, false);
  assert.deepEqual(h.nodes.get('violations').children.map(n => n.textContent), ['INV-01', '<unsafe>']);
});

test('decision mark distinguishes allow, review, block and handoff', async () => {
  for (const [decision, icon] of [['ALLOW', '✓'], ['REDACT', '✂'], ['REVIEW', '?'], ['BLOCK', '×'], ['HANDOFF', '→']]) {
    const h = harness(); await h.init(); await h.turn({ decision });
    assert.equal(h.nodes.get('decision-mark')?.textContent, icon);
  }
});

test('hidden empty state overrides its grid display', () => {
  // CSS contract: author display:grid overrides the browser hidden rule unless explicitly suppressed.
  assert.match(html, /(?:\[hidden\]|\.result-empty\[hidden\])\s*\{\s*display:\s*none\s*!important\s*;/);
});

for (const action of ['init-session', 'check-turn', 'end-session']) {
  test(`${action} excludes overlapping mutations and disables controls until settled`, async () => {
    const h = harness(); if (action !== 'init-session') await h.init();
    h.nodes.get('utterance').value = 'Synthetic text';
    const d = deferred(); h.replies.push(() => d.promise);
    const before = h.requests.length; const pending = h.click(action);
    for (const id of ['init-session', 'check-turn', 'end-session', 'utterance', 'api-key']) assert.equal(h.nodes.get(id).disabled, true, id);
    await h.click('init-session'); await h.click('check-turn'); await h.click('end-session');
    assert.equal(h.requests.length, before + 1);
    d.resolve(response(action === 'init-session' ? { call_id: 'call-1', allowed: true } : verdict())); await pending;
    assert.equal(h.nodes.get('api-key').disabled, false);
  });
}

test('active session cannot be reinitialized or reset to sequence one', async () => {
  const h = harness(); await h.init(); await h.turn();
  h.replies.push({ call_id: 'call-1', allowed: true, duplicate: true });
  await h.click('init-session');
  assert.equal(h.requests.length, 2);
  assert.equal(h.nodes.get('sequence').textContent, 'Next turn: 2');
});

test('unknown duplicate cannot resume with a guessed sequence', async () => {
  const h = harness(); h.replies.push({ call_id: 'old-call', allowed: true, duplicate: true });
  await h.click('init-session');
  assert.equal(h.nodes.get('check-turn').disabled, true);
  assert.match(h.nodes.get('notice').textContent, /duplicate.*(?:resume|sequence)/i);
});

for (const extra of [{ error: 'failure' }, { reasons: ['MISSING_TURN'] }, { reasons: ['OUT_OF_ORDER_TURN'] }, { audit_hash: '' }]) {
  test(`does not consume sequence or text for uncommitted/rejected verdict ${JSON.stringify(extra)}`, async () => {
    const h = harness(); await h.init(); await h.turn(extra);
    assert.equal(h.nodes.get('sequence').textContent, 'Next turn: 1');
    assert.equal(h.nodes.get('utterance').value, 'Synthetic text');
  });
}

test('ordinary BLOCK permits correction but terminal FSM states prevent another check', async () => {
  for (const [decision, state, disabled] of [['BLOCK', 'ACTIVE', false], ['HANDOFF', 'ACTIVE', true], ['BLOCK', 'TERMINATED_PRIVACY_SAFE', true], ['ALLOW', 'CLOSED', true]]) {
    const h = harness(); await h.init(); await h.turn({ decision, fsm_state: state });
    assert.equal(h.nodes.get('check-turn').disabled, disabled, state);
    if (disabled) { const before = h.requests.length; await h.click('check-turn'); assert.equal(h.requests.length, before); }
  }
});

test('uncertain network failure retries identical payload despite changed input', async () => {
  const h = harness(); await h.init(); h.nodes.get('utterance').value = 'Original';
  h.replies.push(() => { throw Error('Connection lost'); }); await h.click('check-turn');
  const first = h.requests[1].body;
  assert.match(h.nodes.get('notice').textContent, /retry|restart/i);
  h.nodes.get('utterance').value = 'Changed'; h.nodes.get('speaker').value = 'borrower';
  h.replies.push(verdict()); await h.click('check-turn');
  assert.equal(h.requests[2].body, first);
  assert.equal(h.nodes.get('sequence').textContent, 'Next turn: 2');
});

test('ending an uncertain turn clears retry state and new sessions start at one', async () => {
  const h = harness(); await h.init(); await h.turn();
  h.nodes.get('utterance').value = 'Original'; h.replies.push(() => { throw Error('Connection lost'); }); await h.click('check-turn');
  const old = JSON.parse(h.requests[2].body);
  h.replies.push({ ended: true }); await h.click('end-session'); await h.init(); await h.turn();
  const fresh = JSON.parse(h.requests.at(-1).body);
  assert.equal(fresh.seq, 1); assert.notEqual(fresh.event_id, old.event_id);
});
