// ブラウザーのタイマーの画面側(assets/js/intervalian-timer.js)の単体テスト。外の部品は使わず、小さな偽の DOM・
// 読み上げ・時計の中に、計算(core)と画面のコードをブラウザーと同じ順に読み込んで動かす。
// 実行: node --test scripts/intervalian-catalog/intervalian_timer_ui.test.js(CI では test_intervalian_timer.py が呼ぶ)
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const JS_DIR = path.join(__dirname, "..", "..", "assets", "js");
const SOURCES = ["intervalian-timer-core.js", "intervalian-timer.js"].map((name) =>
  fs.readFileSync(path.join(JS_DIR, name), "utf8"),
);

const JA_VOICE = { lang: "ja-JP", localService: true, default: true };
const work = (seconds) => ({ type: "work", name: "スクワット", seconds });
const menuData = (menu) => ({
  v: 1,
  routine: false,
  menus: [{ name: "練習", sets: 1, prepare: 0, restBetweenSets: 0, cooldown: 0, ...menu }],
});
// 準備 5 → スクワット 10 → 休憩 6 → セット間休憩 8 → スクワット 10 → 休憩 6(全部で 45 秒)
const MENU = menuData({
  sets: 2, prepare: 5, restBetweenSets: 8, segments: [work(10), { type: "rest", name: "休憩", seconds: 6 }],
});
const FIRST_WORDS = "準備、次は1セットめのスクワット";

function fakeClock() {
  let now = 0;
  let serial = 0;
  const timers = new Map();
  const add = (run, delay, every) => {
    serial += 1;
    timers.set(serial, { run, every, at: now + Math.max(delay || 0, 0) });
    return serial;
  };
  return {
    now: () => now,
    setTimeout: (run, delay) => add(run, delay, 0),
    setInterval: (run, delay) => add(run, delay, delay),
    clear: (id) => timers.delete(id),
    advance(ms) {
      const end = now + ms;
      for (;;) {
        const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0]);
        if (!due.length) break;
        const [id, timer] = due[0];
        now = timer.at;
        if (timer.every) timer.at += timer.every;
        else timers.delete(id);
        timer.run();
      }
      now = end;
    },
  };
}

function fakeElement(dataset = {}) {
  const listeners = {};
  const attributes = {};
  return {
    dataset, style: {}, textContent: "", hidden: false, disabled: false,
    setAttribute(name, value) { attributes[name] = String(value); },
    getAttribute(name) { return name in attributes ? attributes[name] : null; },
    removeAttribute(name) { delete attributes[name]; },
    addEventListener(type, listener) { (listeners[type] = listeners[type] || []).push(listener); },
    click() {
      if (!this.disabled) (listeners.click || []).forEach((listener) => listener({ preventDefault() {} }));
    },
  };
}

// 画面の部品 1 つを作って、コードを読み込む。options.hangs は、声が始まりも終わりも知らせないこと。
function mount(data = MENU, options = {}) {
  const { voices = [JA_VOICE], duration = 500 } = options;
  const clock = fakeClock();
  const state = { hangs: options.hangs === true, skew: 0, inTap: false, cancelledAt: [], errorName: "interrupted" };
  const spoken = [];
  const tones = [];
  let current = null;

  class Utterance {
    constructor(text) { this.text = text; }
  }
  const synth = {
    speaking: false,
    pending: false,
    getVoices: () => voices,
    speak(utterance) {
      spoken.push({ text: utterance.text, at: clock.now(), inTap: state.inTap, utterance });
      current = utterance;
      synth.speaking = true;
      if (state.hangs) return;
      clock.setTimeout(() => current === utterance && utterance.onstart && utterance.onstart({}), 0);
      clock.setTimeout(() => {
        if (current !== utterance) return;
        current = null;
        synth.speaking = false;
      }, duration);
    },
    cancel() {
      state.cancelledAt.push(clock.now());
      const stopped = current;
      current = null;
      synth.speaking = false;
      // 実物と同じで、止められた言葉の知らせは、あとから届く。
      const error = state.errorName;
      if (stopped) clock.setTimeout(() => stopped.onerror && stopped.onerror({ error }), 0);
    },
  };
  class AudioContext {
    constructor() { this.state = "running"; this.currentTime = 0; this.destination = {}; }
    resume() { return Promise.resolve(); }
    createOscillator() {
      const oscillator = {
        frequency: {}, connect() {}, stop() {},
        start: () => tones.push({ frequency: oscillator.frequency.value, at: clock.now() }),
      };
      return oscillator;
    }
    createGain() { return { gain: {}, connect() {} }; }
  }

  const parts = {};
  for (const name of ["type", "set", "routine", "name", "time", "upcoming", "progress", "bar", "total", "message", "live"]) {
    parts[name] = fakeElement();
  }
  const buttons = {};
  for (const action of ["primary", "voice", "prev", "next", "stop"]) {
    buttons[action] = Object.assign(fakeElement({ itimerAction: action }), { disabled: true });
  }
  const script = Object.assign(fakeElement(), { textContent: JSON.stringify(data) });
  const root = fakeElement({ state: "idle" });
  root.querySelector = (selector) => {
    if (selector === "script[data-itimer-data]") return script;
    const match = /^\[data-itimer-([a-z]+)\]$/.exec(selector);
    return match ? parts[match[1]] : null;
  };
  root.querySelectorAll = (selector) => (selector === "[data-itimer-action]" ? Object.values(buttons) : []);

  const window = { speechSynthesis: synth, SpeechSynthesisUtterance: Utterance, AudioContext, addEventListener() {} };
  const document = {
    visibilityState: "visible",
    addEventListener() {},
    querySelectorAll: (selector) => (selector === "[data-itimer]" ? [root] : []),
  };
  const context = vm.createContext({
    window, self: window, document, navigator: {}, SpeechSynthesisUtterance: Utterance,
    // state.skew は、端末の時計の手直し。
    Date: { now: () => 1800000000000 + clock.now() + state.skew },
    setTimeout: clock.setTimeout, clearTimeout: clock.clear, setInterval: clock.setInterval, clearInterval: clock.clear,
  });
  for (const source of SOURCES) vm.runInContext(source, context);

  const tap = (action) => {
    assert.equal(buttons[action].disabled, false, `${action} は押せる`);
    state.inTap = true;
    buttons[action].click();
    state.inTap = false;
  };
  return {
    state, spoken, tones, synth, parts, root, tap,
    advance: (ms) => clock.advance(ms),
    words: () => spoken.map((entry) => entry.text),
  };
}

const seconds = (clockText) => clockText.split(":").reduce((total, part) => total * 60 + Number(part), 0);

test("開始のタップの中で、最初の言葉を言う", () => {
  const page = mount();
  page.tap("primary");
  assert.deepEqual(page.words(), [FIRST_WORDS]);
  assert.equal(page.spoken[0].inTap, true);
});

test("読み上げ中に「次へ」を続けて押すと、cancel のあと間をあけて、最後の 1 つだけを読む", () => {
  const page = mount();
  page.tap("primary");
  page.advance(100);
  page.tap("next");
  page.tap("next");
  page.tap("next");
  assert.equal(page.state.cancelledAt.length, 1);
  assert.deepEqual(page.words(), [FIRST_WORDS], "cancel の直後には speak しない(落ちることがある)");
  page.advance(119);
  assert.equal(page.spoken.length, 1);
  page.advance(1);
  assert.deepEqual(page.words(), [FIRST_WORDS, "セット間休憩、次は2セットめのスクワット"]);
  page.advance(1000);
  assert.equal(page.spoken.length, 2);
});

test("読み終わっていれば、次の言葉は間をあけずに言う", () => {
  const page = mount();
  page.tap("primary");
  page.advance(5000);
  assert.deepEqual(page.words(), [FIRST_WORDS, "アクション、スクワット"]);
  assert.equal(page.spoken[1].at, 5000);
  page.advance(7000);
  assert.equal(page.spoken[2].text, "3");
  assert.equal(page.spoken[2].at, 12000);
  assert.equal(page.state.cancelledAt.length, 0);
});

for (const action of ["stop", "primary"]) {
  test(`間をあけて待っている言葉は、${action === "stop" ? "やめる" : "一時停止"}と読まない`, () => {
    const page = mount();
    page.tap("primary");
    page.advance(100);
    page.tap("next");
    page.tap(action);
    page.advance(1000);
    assert.deepEqual(page.words(), [FIRST_WORDS]);
  });
}

for (const [label, voices] of [["日本語の声がある", [JA_VOICE]], ["声の一覧が空", []]]) {
  test(`読み始めの知らせが一度も来なければ、3 秒で合図の音に切り替えて 1 回鳴らす(${label})`, () => {
    const page = mount(MENU, { voices, hangs: true });
    page.tap("primary");
    page.advance(2999);
    assert.equal(page.parts.message.textContent, "");
    assert.equal(page.tones.length, 0);
    page.advance(1);
    assert.match(page.parts.message.textContent, /合図の音/);
    assert.equal(page.tones.length, 1, "切り替えたその場で 1 回");
    page.advance(2000);
    assert.equal(page.tones.length, 2, "次の手順も合図の音");
    assert.equal(page.spoken.length, 1);
  });
}

test("読み始めの知らせが一度でも来たあとは、次の言葉が始まらなくても切り替えない", () => {
  const page = mount();
  page.tap("primary");
  page.advance(1000);
  page.state.hangs = true;
  page.advance(20000);
  assert.equal(page.parts.message.textContent, "");
  assert.equal(page.tones.length, 0);
});

for (const action of ["stop", "primary", "voice"]) {
  test(`始まる前に自分で止めたら(${action})、合図の音に切り替えない`, () => {
    const page = mount(MENU, { hangs: true });
    page.tap("primary");
    page.advance(1000);
    page.tap(action);
    page.advance(10000);
    assert.equal(page.parts.message.textContent, "");
  });
}

test("端末の時計が 1 時間もどっても、残り時間は手順の長さを超えず、手順ももどらない", () => {
  const page = mount();
  page.tap("primary");
  page.advance(8000);
  assert.equal(page.parts.name.textContent, "スクワット");
  assert.equal(page.parts.time.textContent, "0:07");
  page.state.skew = -3600 * 1000;
  page.advance(200);
  assert.equal(page.parts.name.textContent, "スクワット");
  assert.ok(seconds(page.parts.time.textContent) <= 10, page.parts.time.textContent);
  assert.ok(seconds(page.parts.total.textContent) <= 45, page.parts.total.textContent);
  page.advance(7000);
  assert.equal(page.parts.name.textContent, "休憩", "もどったあとも、時間は進む");
});

test("端末の時計がもどっても、一時停止と再開で残り時間は変わらない", () => {
  const page = mount();
  page.tap("primary");
  page.advance(8000);
  page.tap("primary");
  page.state.skew = -3600 * 1000;
  page.tap("primary");
  assert.equal(page.parts.time.textContent, "0:07");
});

test("声オフでは話さず、合図の音も鳴らさない", () => {
  const page = mount();
  page.tap("voice");
  page.tap("primary");
  page.advance(60000);
  assert.equal(page.root.dataset.state, "done");
  assert.deepEqual(page.words(), []);
  assert.equal(page.tones.length, 0);
});

for (const errorName of ["interrupted", "canceled"]) {
  test(`自分で止めた知らせ(${errorName})では、合図の音に切り替えない`, () => {
    const page = mount();
    page.state.errorName = errorName;
    page.tap("primary");
    page.advance(100);
    page.tap("next");
    page.advance(1000);
    assert.equal(page.parts.message.textContent, "");
    assert.equal(page.tones.length, 0);
    assert.equal(page.words()[1], "アクション、スクワット");
  });
}

test("読み上げの本当の失敗では、合図の音に切り替える", () => {
  const page = mount();
  page.tap("primary");
  page.spoken[0].utterance.onerror({ error: "synthesis-failed" });
  assert.match(page.parts.message.textContent, /合図の音/);
});

test("声オフで開始して一時停止し、声をオンにして再開すると、そのタップの中で今の手順を言う", () => {
  const page = mount();
  page.tap("voice");
  page.tap("primary");
  page.advance(6000);
  page.tap("primary");
  page.tap("voice");
  assert.deepEqual(page.words(), []);
  page.tap("primary");
  assert.deepEqual(page.words(), ["アクション、スクワット"]);
  assert.equal(page.spoken[0].inTap, true);
});

test("一度話したあとの再開では、手順を言い直さない", () => {
  const page = mount();
  page.tap("primary");
  page.advance(6000);
  page.tap("primary");
  page.tap("primary");
  page.advance(100);
  assert.equal(page.spoken.length, 2);
});

test("最後の手順で「次へ」を押して終わると、読みかけの声を止める", () => {
  const page = mount();
  page.tap("primary");
  for (let count = 0; count < 5; count += 1) {
    page.advance(1000);
    page.tap("next");
  }
  page.advance(200);
  assert.equal(page.words().at(-1), "休憩");
  assert.equal(page.synth.speaking, true);
  page.tap("next");
  assert.equal(page.root.dataset.state, "done");
  assert.equal(page.synth.speaking, false);
});

test("最後の手順で「次へ」を押して終わると、待っていた言葉も読まない", () => {
  const page = mount();
  page.tap("primary");
  for (let count = 0; count < 4; count += 1) {
    page.advance(1000);
    page.tap("next");
  }
  page.advance(200);
  page.tap("next");
  page.tap("next");
  assert.equal(page.root.dataset.state, "done");
  const before = page.spoken.length;
  page.advance(1000);
  assert.equal(page.spoken.length, before);
});

test("時間どおりに終わるときは、最後の「1」を切らない", () => {
  const page = mount(menuData({ segments: [work(8)] }), { duration: 1500 });
  page.tap("primary");
  page.advance(8000);
  assert.equal(page.root.dataset.state, "done");
  const last = page.spoken.at(-1);
  assert.equal(last.text, "1");
  assert.equal(page.synth.speaking, true);
  assert.ok(page.state.cancelledAt.every((at) => at <= last.at), "「1」を読み始めたあとに cancel していない");
});
