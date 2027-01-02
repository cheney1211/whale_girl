'use strict';

// 恢复 FalseVergil 在 #213 提交的六个证据回归场景，沿用 4.9 的异步关闭流程。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const personCard = require('../src/memory/personCard');
const { Store } = require('../src/memory/store');
const { extractEpisode } = require('../src/memory/extractor');

function tempStore() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'whale-ep-'));
  return { store: new Store({ file: path.join(dir, 'data', 'store.json') }), dir };
}

function cleanup(dir) {
  fs.rmSync(dir, { recursive: true, force: true, maxRetries: 8, retryDelay: 60 });
}

// 现场：模型把机器人自己「先猜卡点」「不装懂」的话当证据，写成了用户的性格。
test('episode 抽取：性格标签只认本人消息作证据，不足两条就丢', async () => {
  const llm = {
    isMock: false,
    async complete() {
      return JSON.stringify({ summary: '聊论文', traits: [
        { uid: 'u1', text: '爱用反问回避正面回答', confidence: 0.75, evidence: ['m1', 'm3'] },
        { uid: 'u1', text: '喜欢先猜对方卡在哪', confidence: 0.8, evidence: ['m2', 'm4'] },
        { uid: 'u1', text: '说话很直接', confidence: 0.7, evidence: ['m1', 'm2'] },
        { uid: 'u1', text: '爱接别人的梗', confidence: 0.7, evidence: ['m5', 'm6'] },
        { uid: 'u1', text: '做事拖延', confidence: 0.7 },
      ] });
    },
  };
  const out = await extractEpisode({
    messages: [
      { id: 'm1', role: 'user', uid: 'u1', name: '小海', text: '你猜猜啊' },
      { id: 'm2', role: 'assistant', text: '猜可以，卡的多半是结论' },
      { id: 'm3', role: 'user', uid: 'u1', name: '小海', text: '感觉你看不懂呢' },
      { id: 'm4', role: 'assistant', text: '真看不懂我也会直说，不装懂' },
      { id: 'm5', role: 'user', uid: 'u2', name: '阿杰', text: '哈哈哈' },
      { id: 'm6', role: 'user', uid: 'u2', name: '阿杰', text: '绝了' },
    ],
    speakers: [{ uid: 'u1', name: '小海' }, { uid: 'u2', name: '阿杰' }],
    llm,
  });
  assert.deepEqual(out.traits.map((t) => t.text), ['爱用反问回避正面回答']);
  assert.deepEqual(out.traits[0].evidence, ['m1', 'm3']);
});

test('episode 抽取：事实必须有本人证据，证据全是别人的、没给证据的都丢', async () => {
  const llm = {
    isMock: false,
    async complete() {
      return JSON.stringify({ summary: '聊论文', facts: [
        { uid: 'u1', text: '论文卡在结论部分', confidence: 0.8, evidence: ['m2'] },
        { uid: 'u1', text: '正在写论文', confidence: 0.9, evidence: ['m1'] },
        { uid: 'u1', text: '觉得写论文很累', confidence: 0.8 },
      ] });
    },
  };
  const out = await extractEpisode({
    messages: [
      { id: 'm1', role: 'user', uid: 'u1', name: '小海', text: '写论文好累' },
      { id: 'm2', role: 'assistant', text: '卡的多半是结论吧' },
    ],
    speakers: [{ uid: 'u1', name: '小海' }],
    llm,
  });
  assert.deepEqual(out.facts.map((f) => f.text), ['正在写论文']);
});

test('episode 落卡：模型没给证据的性格标签不拿整段用户消息顶替', async () => {
  const { store, dir } = tempStore();
  const key = 'wechat:u:a';
  try {
    const t0 = Date.now() - 60000;
    store.appendMessage(key, { role: 'user', name: '小海', uid: 'u1', text: '写论文好累', ts: t0 });
    store.appendMessage(key, { role: 'assistant', name: '鲸鲸', text: '卡在哪了', ts: t0 + 1000 });
    store.appendMessage(key, { role: 'user', name: '小海', uid: 'u1', text: '你猜猜啊', ts: t0 + 2000 });
    store.appendMessage(key, { role: 'assistant', name: '鲸鲸', text: '多半是结论', ts: t0 + 3000 });
    const llm = {
      isMock: false,
      async complete() {
        return JSON.stringify({ summary: '聊论文', traits: [
          { uid: 'u1', text: '喜欢先猜对方卡在哪', confidence: 0.8 },
          { uid: 'u1', text: '爱用反问回避正面回答', confidence: 0.75, evidence: ['msg_1', 'msg_3'] },
        ] });
      },
    };
    await store.closeEpisode(key, { llm, now: Date.now() });
    const chat = store.chatStore.chats.get(key);
    const card = store.chatStore.getCard(chat, 'u1');
    assert.deepEqual(personCard.activeTraits(card).map((t) => t.text), ['爱用反问回避正面回答']);
  } finally {
    try { await store.close(); } finally { cleanup(dir); }
  }
});

// 已有「喜欢茶」，本段只聊天气，模型返回一条没有证据的「喜欢咖啡」，
// 同 subject+key 写入就把旧事实顶掉了。
test('episode 落卡：没有本人证据的事实不写入，也不会覆盖已有事实', async () => {
  const record = require('../src/memory/record');
  const recordStore = require('../src/memory/recordStore');
  const { store, dir } = tempStore();
  const key = 'wechat:u:a';
  try {
    store.appendMessage(key, { role: 'user', name: '小海', uid: 'u1', text: '今天天气很好', ts: Date.now() - 60000 });
    const chat = store.chatStore.chats.get(key);
    store.chatStore.ensurePerson(chat, 'u1', '小海');
    // 4.3 起长期事实只存在 subjects 记录里
    const [tea] = record.mergeFacts([], [{ subject: 'self', key: 'preference:drink', text: '喜欢茶', confidence: 0.9, kind: 'preference' }],
      { uid: 'u1', scope: `chat:${chat.hash}`, source: { chatId: chat.chatId, messageIds: ['msg_0'] }, now: Date.now() - 120000 });
    recordStore.writeSubjects(store.memoryDir, 'u1', [tea]);
    const llm = {
      isMock: false,
      async complete() {
        return JSON.stringify({ summary: '聊天气', facts: [{ uid: 'u1', subject: 'self', key: 'preference:drink', operation: 'set', text: '喜欢咖啡', confidence: 0.9 }] });
      },
    };
    await store.closeEpisode(key, { llm, now: Date.now() });
    const after = personCard.activePreferences(store.chatStore.getCard(chat, 'u1'));
    assert.deepEqual(after.map((p) => p.text), ['喜欢茶']);
    const subjects = recordStore.readSubjects(store.memoryDir, 'u1');
    assert.equal(subjects.some((r) => r.text === '喜欢咖啡'), false, '无证据的事实连归档记录都不该留下');
    assert.equal(subjects.find((r) => r.id === tea.id).state, 'active');
  } finally {
    try { await store.close(); } finally { cleanup(dir); }
  }
});

test('episode 抽取：证据写成字符串也要核对，机器人的话不能当本人证据', async () => {
  const llm = {
    isMock: false,
    async complete() {
      return JSON.stringify({ summary: '聊论文', facts: [{ uid: 'u1', text: '论文卡在结论部分', confidence: 0.8, evidence: 'm2' }] });
    },
  };
  const out = await extractEpisode({
    messages: [
      { id: 'm1', role: 'user', uid: 'u1', name: '小海', text: '写论文好累' },
      { id: 'm2', role: 'assistant', text: '卡的多半是结论吧' },
    ],
    speakers: [{ uid: 'u1', name: '小海' }],
    llm,
  });
  assert.deepEqual(out.facts, []);
});

test('episode 抽取：同一条证据写两遍不能凑够性格门槛', async () => {
  const llm = {
    isMock: false,
    async complete() {
      return JSON.stringify({ summary: '闲聊', traits: [{ uid: 'u1', text: '说话很直接', confidence: 0.8, evidence: ['m1', 'm1'] }] });
    },
  };
  const out = await extractEpisode({
    messages: [{ id: 'm1', role: 'user', uid: 'u1', name: '小海', text: '直说吧，不行' }],
    speakers: [{ uid: 'u1', name: '小海' }],
    llm,
  });
  assert.deepEqual(out.traits, []);
});

test('episode 抽取：超长紧凑合法 JSON 不应触发 looksDegenerate 误重试，非 JSON 跑飞仍重试', async () => {
  const { Readable } = require('node:stream');
  const { DeepSeekClient } = require('../src/llm/client');

  const makeFakeClient = (replies) => {
    const warnings = [];
    const logger = {
      warn: (msg) => warnings.push(String(msg)),
      info: () => {},
      debug: () => {},
    };
    const client = new DeepSeekClient({
      logger,
      config: {
        provider: 'deepseek',
        deepseek: {
          apiKey: 'mock-model-key',
          baseUrl: 'https://api.deepseek.com',
          model: 'deepseek-flash',
          timeoutMs: 5000,
          thinking: false,
        },
        paths: {},
        env: {},
      },
    });
    let calls = 0;
    client._post = async () => {
      const idx = calls++;
      const raw = JSON.stringify({
        choices: [{ finish_reason: 'stop', message: { role: 'assistant', content: replies[Math.min(idx, replies.length - 1)] } }],
        usage: { prompt_tokens: 50, completion_tokens: 200 },
      });
      const res = Object.assign(Readable.from([Buffer.from(raw)]), { statusCode: 200 });
      return { req: { destroy() {} }, res };
    };
    return { client, warnings, getCalls: () => calls };
  };

  // 构造 >500 字且不含任何中文标点/换行的单行紧凑合法 JSON，复现 03:48:07 告警现场。
  const compactJson = JSON.stringify({
    summary: 'a'.repeat(120),
    facts: [
      { uid: 'u1', subject: 'self', key: 'preference:drink', operation: 'set', text: 'likes coffee', kind: 'preference', confidence: 0.9, evidence: ['m1'] },
      { uid: 'u1', subject: 'self', key: 'preference:food', operation: 'set', text: 'likes ramen', kind: 'preference', confidence: 0.85, evidence: ['m1'] },
      { uid: 'u1', subject: 'self', key: 'hobby:music', operation: 'set', text: 'plays guitar', kind: 'preference', confidence: 0.8, evidence: ['m1'] },
    ],
    traits: [],
    events: [],
    threads: [],
    relations: [],
  });
  assert.ok(compactJson.length > 500);
  assert.equal(/[，。！？!?；;、…~～\n]/.test(compactJson), false);

  const okCase = makeFakeClient([compactJson]);
  const out = await extractEpisode({
    messages: [{ id: 'm1', role: 'user', uid: 'u1', name: '小海', text: '我喜欢咖啡拉面和吉他' }],
    speakers: [{ uid: 'u1', name: '小海' }],
    llm: okCase.client,
    logger: { warn: (msg) => okCase.warnings.push(String(msg)) },
  });
  assert.equal(okCase.getCalls(), 1, '合法紧凑 JSON 不应触发保守参数重试');
  assert.equal(okCase.warnings.filter((w) => w.includes('疑似跑飞')).length, 0, '不应误报疑似跑飞');
  assert.equal(out.facts.length, 3);

  // 对照：非 JSON 且无标点的长文本仍应保留 looksDegenerate 重试保护。
  const badText = '啊'.repeat(120);
  const badCase = makeFakeClient([badText, compactJson]);
  const out2 = await extractEpisode({
    messages: [{ id: 'm1', role: 'user', uid: 'u1', name: '小海', text: '我喜欢咖啡拉面和吉他' }],
    speakers: [{ uid: 'u1', name: '小海' }],
    llm: badCase.client,
    logger: { warn: (msg) => badCase.warnings.push(String(msg)) },
  });
  assert.equal(badCase.getCalls(), 2, '非 JSON 跑飞文本仍应重试一次');
  assert.equal(badCase.warnings.filter((w) => w.includes('疑似跑飞')).length, 1);
  assert.equal(out2.facts.length, 3);
});
