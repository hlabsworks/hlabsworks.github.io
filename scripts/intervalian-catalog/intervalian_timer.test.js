// ブラウザーのタイマーの計算(assets/js/intervalian-timer-core.js)の単体テスト。
// 実行: node --test scripts/intervalian-catalog/intervalian_timer.test.js
// (CI では test_intervalian_timer.py がこのファイルを呼ぶ)
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const core = require(path.join(__dirname, "..", "..", "assets", "js", "intervalian-timer-core.js"));

const work = (name, seconds, extra = {}) => ({ type: "work", name, seconds, ...extra });
const rest = (name, seconds, extra = {}) => ({ type: "rest", name, seconds, ...extra });

function menu(overrides = {}) {
  return {
    name: "タバタ",
    sets: 2,
    prepare: 10,
    restBetweenSets: 0,
    cooldown: 0,
    segments: [work("スクワット", 20), rest("休憩", 10)],
    ...overrides,
  };
}

const single = (overrides) => ({ v: 1, routine: false, menus: [menu(overrides)] });
const phasesOf = (overrides) => core.expandMenus(single(overrides));
const texts = (phases) => phases.map((_, index) => core.announcement(phases, index).text);
const at = (seconds) => seconds * 1000;

test("手順は、準備、セット数ぶんの手順、間のセット間休憩、クールダウンの順に並ぶ", () => {
  const phases = phasesOf({ sets: 3, restBetweenSets: 60, cooldown: 30, segments: [work("A", 40), rest("休", 20)] });
  assert.deepEqual(
    phases.map((p) => [p.type, p.seconds, p.setIndex, p.betweenSets === true]),
    [
      ["prepare", 10, 1, false],
      ["work", 40, 1, false], ["rest", 20, 1, false], ["rest", 60, 1, true],
      ["work", 40, 2, false], ["rest", 20, 2, false], ["rest", 60, 2, true],
      ["work", 40, 3, false], ["rest", 20, 3, false],
      ["cooldown", 30, 3, false],
    ],
    "セット間休憩は、最後のセットのあとには入らない",
  );
  // アプリの MenuDurationCalculator と同じ式。
  assert.equal(core.totalSeconds(phases), 10 + 3 * 60 + 2 * 60 + 30);
});

test("準備もクールダウンもセット間休憩も 0 なら、その手順は作らない", () => {
  const phases = phasesOf({ prepare: 0, restBetweenSets: 0, cooldown: 0, sets: 1 });
  assert.deepEqual(phases.map((p) => p.type), ["work", "rest"]);
});

test("読み上げは、アプリの決まりと同じ言葉になる(準備・アクション・休憩・セット間休憩・次の無い休憩)", () => {
  const phases = phasesOf({
    sets: 2,
    segments: [work("スクワット", 20), rest("休憩", 10), work("腕立て", 20), rest("休憩", 10)],
  });
  assert.deepEqual(texts(phases), [
    "準備、次は1セットめのスクワット",
    "アクション、スクワット",
    "休憩、次は腕立て",
    "アクション、腕立て",
    // ステップの休憩でも、次の運動がつぎのセットなら、アプリはセット間休憩と読む。
    "セット間休憩、次は2セットめのスクワット",
    "アクション、スクワット",
    "休憩、次は腕立て",
    "アクション、腕立て",
    "休憩",
  ]);
  for (const index of phases.keys()) assert.equal(core.announcement(phases, index).lang, "ja-JP");
});

test("メニュー設定のセット間休憩も、次のセットの運動を言う", () => {
  const phases = phasesOf({ sets: 2, prepare: 0, restBetweenSets: 30, segments: [work("A", 20)] });
  assert.deepEqual(texts(phases), ["アクション、A", "セット間休憩、次は2セットめのA", "アクション、A"]);
});

test("次が運動でない準備と休憩は種類の名前を、名前の付いた休憩は名前を言う", () => {
  const phases = phasesOf({ sets: 1, prepare: 10, cooldown: 30, segments: [rest("深呼吸", 20), rest("休憩", 10)] });
  assert.deepEqual(texts(phases), ["準備", "深呼吸", "休憩", "クールダウン"]);
});

test("名前の付いた休憩は、種類ではなく名前で言い、次の運動が同じセットなら名前を続ける", () => {
  const phases = phasesOf({ sets: 1, prepare: 0, segments: [work("吸う", 4), rest("止める", 4), work("吐く", 4)] });
  assert.deepEqual(texts(phases), ["アクション、吸う", "止める、次は吐く", "アクション、吐く"]);
});

test("名前の付いた休憩の次の運動が次のセットなら「nセットめの」を付け、次が無ければ名前だけを言う", () => {
  const phases = phasesOf({ sets: 2, prepare: 0, segments: [work("速歩", 180), rest("ゆっくり", 180)] });
  assert.deepEqual(texts(phases), [
    "アクション、速歩", "ゆっくり、次は2セットめの速歩", "アクション、速歩", "ゆっくり",
  ]);
});

test("名前の付いた休憩の次が運動でなければ(セット間休憩・クールダウン)、名前だけを言う", () => {
  const phases = phasesOf({
    sets: 2, prepare: 0, restBetweenSets: 30, cooldown: 30, segments: [work("A", 20), rest("深呼吸", 10)],
  });
  assert.deepEqual(texts(phases), [
    "アクション、A", "深呼吸", "セット間休憩、次は2セットめのA", "アクション、A", "深呼吸", "クールダウン",
  ]);
});

test("名前の付いた休憩も、言語の指定があれば名前だけをその言語で読み、次の運動が指定付きなら名前だけにする", () => {
  const phases = core.expandMenus(single({
    sets: 1, prepare: 0,
    segments: [rest("Breathe out.", 5, { lang: "en" }), work("スクワット", 20), rest("ゆっくり", 10), work("Jump.", 20, { lang: "en" })],
  }));
  assert.deepEqual(phases.map((_, i) => core.announcement(phases, i)), [
    { text: "Breathe out.", lang: "en-US" },
    { text: "アクション、スクワット", lang: "ja-JP" },
    { text: "ゆっくり", lang: "ja-JP" },
    { text: "Jump.", lang: "en-US" },
  ]);
});

test("端末の時計がもどった分は足して、前の値より小さくならない時刻を返す", () => {
  const readings = [1000, 2000, 500, 700, 1700, 9000];
  const clock = core.createClock(() => readings.shift());
  assert.deepEqual([clock(), clock(), clock(), clock(), clock(), clock()], [1000, 2000, 2000, 2200, 3200, 10500]);
});

test("名前の無い運動は「アクション」と読み、次の案内にも使う", () => {
  const phases = phasesOf({ sets: 1, segments: [work("", 20), rest("休憩", 10), work("", 20)] });
  assert.deepEqual(texts(phases), [
    "準備、次は1セットめのアクション", "アクション", "休憩、次はアクション", "アクション",
  ]);
});

test("ルーティンは、メニューが変わる手順の前にメニュー名を付ける", () => {
  const data = {
    v: 1,
    routine: true,
    menus: [
      menu({ name: "朝", sets: 1, prepare: 10, segments: [work("A", 20)] }),
      menu({ name: "合間の休憩", sets: 1, prepare: 0, segments: [rest("休憩", 30)] }),
      menu({ name: "夜", sets: 1, prepare: 10, segments: [work("B", 20)] }),
    ],
  };
  const phases = core.expandMenus(data);
  assert.deepEqual(texts(phases), [
    "朝。準備、次は1セットめのA",
    "アクション、A",
    "合間の休憩。休憩",
    "夜。準備、次は1セットめのB",
    "アクション、B",
  ]);
  assert.deepEqual(phases.map((p) => p.menuIndex), [0, 0, 1, 2, 2]);
  assert.equal(core.totalSeconds(phases), 30 + 30 + 30);
});

test("ルーティンでないメニューには、メニュー名を付けない", () => {
  assert.equal(texts(phasesOf({ sets: 1 }))[0], "準備、次は1セットめのスクワット");
});

test("メニューの変わり目が準備の無いメニューでも、名前を付ける", () => {
  const phases = core.expandMenus({
    v: 1,
    routine: true,
    menus: [
      menu({ name: "一", sets: 1, prepare: 0, segments: [work("A", 20)] }),
      menu({ name: "二", sets: 1, prepare: 0, segments: [work("B", 20)] }),
    ],
  });
  assert.deepEqual(texts(phases), ["一。アクション、A", "二。アクション、B"]);
});

test("言語の指定がある運動は、その言語で名前だけを読み、直前の案内でも名前を言わない", () => {
  const phases = core.expandMenus({
    v: 1,
    routine: true,
    menus: [menu({ name: "練習", sets: 2, prepare: 10, segments: [work("Good morning.", 20, { lang: "en" }), rest("休憩", 10)] })],
  });
  assert.deepEqual(phases.map((_, i) => core.announcement(phases, i)), [
    { text: "練習。準備", lang: "ja-JP" },
    { text: "Good morning.", lang: "en-US" },
    { text: "休憩", lang: "ja-JP" },
    { text: "Good morning.", lang: "en-US" },
    { text: "休憩", lang: "ja-JP" },
  ]);
});

test("画面の手順の名前は、ステップ名、無ければ種類の名前。セット間の休憩はそう出す", () => {
  const phases = phasesOf({ sets: 2, restBetweenSets: 30, cooldown: 10, segments: [work("", 20), rest("深呼吸", 10)] });
  assert.deepEqual(phases.map(core.stepName), [
    "準備", "アクション", "深呼吸", "セット間休憩", "アクション", "深呼吸", "クールダウン",
  ]);
  assert.deepEqual(phases.map((p) => core.typeLabel(p.type)), [
    "準備", "アクション", "休憩", "休憩", "アクション", "休憩", "クールダウン",
  ]);
});

test("開始すると最初の手順を知らせ、時間が過ぎると次の手順を 1 回だけ知らせる", () => {
  const player = core.createPlayer(phasesOf({}));
  assert.equal(player.snapshot(0).status, "idle");
  assert.deepEqual(player.start(0), [{ type: "phase", index: 0 }]);
  assert.deepEqual(player.tick(at(5)), []);
  assert.deepEqual(player.tick(at(10)), [{ type: "phase", index: 1 }]);
  assert.deepEqual(player.tick(at(10) + 100), []);
  assert.deepEqual(player.snapshot(at(12)), {
    status: "running", index: 1, remaining: 18, totalRemaining: 58, progress: 12 / 70,
  });
});

test("時間は開始からの差で出すので、間引かれて戻っても正しい手順と残り時間になる", () => {
  const player = core.createPlayer(phasesOf({}));
  player.start(0);
  // 準備 10 + 運動 20 の 5 秒後(休憩の途中)まで飛ぶ。通り過ぎた手順は知らせない。
  assert.deepEqual(player.tick(at(35)), [{ type: "phase", index: 2 }]);
  assert.equal(player.snapshot(at(35)).remaining, 5);
});

test("長い手順の終わりの 3 秒は、3・2・1 を 1 回ずつ知らせる", () => {
  const player = core.createPlayer(phasesOf({}));
  player.start(0);
  const spoken = [];
  for (let ms = 100; ms <= at(10); ms += 100) spoken.push(...player.tick(ms));
  assert.deepEqual(spoken, [
    { type: "countdown", seconds: 3 }, { type: "countdown", seconds: 2 }, { type: "countdown", seconds: 1 },
    { type: "phase", index: 1 },
  ]);
});

test("5 秒以下の手順は、数えない", () => {
  const player = core.createPlayer(phasesOf({ prepare: 0, sets: 1, segments: [work("A", 5), work("B", 6)] }));
  player.start(0);
  const spoken = [];
  for (let ms = 100; ms < at(11); ms += 100) spoken.push(...player.tick(ms));
  assert.deepEqual(spoken, [
    { type: "phase", index: 1 },
    { type: "countdown", seconds: 3 }, { type: "countdown", seconds: 2 }, { type: "countdown", seconds: 1 },
  ]);
});

test("手順が変わった回は、数える声を重ねない", () => {
  const player = core.createPlayer(phasesOf({}));
  player.start(0);
  // 運動の残り 2 秒の位置まで一度に飛ぶ。
  assert.deepEqual(player.tick(at(28)), [{ type: "phase", index: 1 }]);
  assert.deepEqual(player.tick(at(28) + 200), []);
  assert.deepEqual(player.tick(at(29)), [{ type: "countdown", seconds: 1 }]);
});

test("一時停止のあいだは進まず、再開すると残り時間から続く", () => {
  const player = core.createPlayer(phasesOf({}));
  player.start(0);
  player.tick(at(5));
  player.pause(at(5));
  assert.equal(player.snapshot(at(60)).status, "paused");
  assert.deepEqual(player.tick(at(60)), []);
  assert.equal(player.snapshot(at(60)).remaining, 5);
  player.resume(at(60));
  assert.equal(player.snapshot(at(61)).remaining, 4);
  assert.deepEqual(player.tick(at(65)), [{ type: "phase", index: 1 }]);
});

test("次へは手順の頭から、前へは一つ前の手順の頭から。一時停止中は動かない", () => {
  const player = core.createPlayer(phasesOf({}));
  player.start(0);
  assert.deepEqual(player.next(at(1)), [{ type: "phase", index: 1 }]);
  assert.equal(player.snapshot(at(1)).remaining, 20);
  assert.deepEqual(player.prev(at(2)), [{ type: "phase", index: 0 }]);
  assert.equal(player.snapshot(at(2)).remaining, 10);
  assert.deepEqual(player.prev(at(3)), [{ type: "phase", index: 0 }], "最初の手順では、頭に戻る");
  player.pause(at(4));
  assert.deepEqual(player.next(at(5)), []);
  assert.deepEqual(player.prev(at(5)), []);
});

test("最後の手順で次へを押すと終わる", () => {
  const player = core.createPlayer(phasesOf({ prepare: 0, sets: 1 }));
  player.start(0);
  player.next(0);
  assert.deepEqual(player.next(at(1)), [{ type: "done" }]);
  assert.equal(player.snapshot(at(1)).status, "done");
});

test("終わりは 1 回だけ知らせ、残りは 0、進み具合は 1 になる", () => {
  const player = core.createPlayer(phasesOf({}));
  player.start(0);
  assert.deepEqual(player.tick(at(70)), [{ type: "done" }]);
  assert.deepEqual(player.tick(at(71)), []);
  assert.deepEqual(player.snapshot(at(71)), {
    status: "done", index: 4, remaining: 0, totalRemaining: 0, progress: 1,
  });
});

test("やめると最初の状態に戻り、もう一度始められる", () => {
  const player = core.createPlayer(phasesOf({}));
  player.start(0);
  player.tick(at(15));
  player.stop();
  assert.deepEqual(player.snapshot(at(15)), {
    status: "idle", index: 0, remaining: 10, totalRemaining: 70, progress: 0,
  });
  assert.deepEqual(player.start(at(100)), [{ type: "phase", index: 0 }]);
  assert.equal(player.snapshot(at(101)).remaining, 9);
});

test("0 秒の手順は、飛ばす(前へでも止まらない)", () => {
  const player = core.createPlayer(phasesOf({ prepare: 0, sets: 1, segments: [work("A", 10), work("Z", 0), work("B", 10)] }));
  player.start(0);
  assert.deepEqual(player.tick(at(10)), [{ type: "phase", index: 2 }]);
  assert.deepEqual(player.prev(at(11)), [{ type: "phase", index: 0 }]);
  assert.deepEqual(player.next(at(11)), [{ type: "phase", index: 2 }]);
});

test("すべて 0 秒のメニューは、開始してすぐ終わる", () => {
  const player = core.createPlayer(phasesOf({ prepare: 0, sets: 1, segments: [work("Z", 0)] }));
  assert.deepEqual(player.start(0), [{ type: "done" }]);
  assert.equal(player.snapshot(0).status, "done");
});

test("自由に決める値は、範囲に直し、読めない値は初めの値にする", () => {
  assert.deepEqual(core.normalizeCustom({ prepare: "-5", work: "0", rest: "abc", rounds: "1000" }), {
    prepare: 0, work: 1, rest: 10, rounds: 99,
  });
  assert.deepEqual(core.normalizeCustom({ prepare: "100000", work: "99999", rest: "99999", rounds: "0" }), {
    prepare: 600, work: 3600, rest: 3600, rounds: 1,
  });
  assert.deepEqual(core.normalizeCustom({ prepare: "", work: "20.6", rest: "  7 ", rounds: "Infinity" }), {
    prepare: 10, work: 21, rest: 7, rounds: 8,
  });
});

test("自由に決めた設定は、回数ぶんの運動と、間の休憩になる", () => {
  const phases = core.expandMenus(core.customData({ prepare: 10, work: 30, rest: 15, rounds: 3 }));
  assert.deepEqual(phases.map((p) => [p.type, p.seconds]), [
    ["prepare", 10], ["work", 30], ["rest", 15], ["work", 30], ["rest", 15], ["work", 30],
  ]);
  assert.deepEqual(texts(phases).slice(0, 3), [
    "準備、次は1セットめのアクション", "アクション", "セット間休憩、次は2セットめのアクション",
  ]);
  const zero = core.expandMenus(core.customData({ prepare: 0, work: 30, rest: 0, rounds: 2 }));
  assert.deepEqual(zero.map((p) => p.type), ["work", "work"], "0 秒の準備と休憩は作らない");
});

test("残り時間の表示", () => {
  assert.deepEqual([0, 9, 60, 61, 3599, 3600, 8400].map(core.formatClock), [
    "0:00", "0:09", "1:00", "1:01", "59:59", "1:00:00", "2:20:00",
  ]);
});

test("声は、端末の中の日本語を先に、無ければほかの日本語を選ぶ", () => {
  const english = { name: "A", lang: "en-US", localService: true };
  const cloud = { name: "B", lang: "ja-JP", localService: false };
  const local = { name: "C", lang: "ja_JP", localService: true };
  assert.equal(core.chooseVoice([english, cloud, local], "ja-JP"), local);
  assert.equal(core.chooseVoice([english, cloud], "ja-JP"), cloud);
  assert.equal(core.chooseVoice([english], "ja-JP"), null);
  assert.equal(core.chooseVoice([], "ja-JP"), null);
  assert.equal(core.chooseVoice([english, local], "en-US"), english);
});

test("端末の中の日本語の声が複数あるときは、端末の標準の声を選ぶ", () => {
  const first = { name: "A", lang: "ja-JP", localService: true, default: false };
  const standard = { name: "B", lang: "ja-JP", localService: true, default: true };
  const cloud = { name: "C", lang: "ja-JP", localService: false, default: true };
  assert.equal(core.chooseVoice([cloud, first, standard], "ja-JP"), standard);
  assert.equal(core.chooseVoice([cloud, first], "ja-JP"), first);
});
