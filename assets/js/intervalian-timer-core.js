// ブラウザーで使うタイマーの計算。画面(DOM)には触らない(Node の単体テストが直接読む)。
// 手順の並びと読み上げる言葉は、アプリと同じ結果になるようにする。出典: IntervalMenuEditor の
// lib/domain/logic/phase_planner.dart、timer_engine.dart、lib/features/timer/timer_controller.dart、
// lib/l10n/app_ja.arb の voicePhaseStart…(origin/main、2026-12-27 に確認)。違いは、名前の付いた休憩を名前で
// 言うことだけ(何をする時間かは名前でしか分からないため。アプリにも同じ直しを提案する)。
(function (root) {
  "use strict";

  const TYPE_LABELS = { prepare: "準備", work: "アクション", rest: "休憩", cooldown: "クールダウン" };
  const VOICE_LANG = "ja-JP";
  // ステップ名に言語の指定があるときの、読み上げの言語。
  const STEP_LANGS = { en: "en-US" };
  const COUNTDOWN_FROM = 3;
  // これ以下の長さの手順は、数える声が始まりの言葉に重なるので、数えない。
  const NO_COUNTDOWN_UP_TO_SECONDS = 5;
  // 自由に決めるときの範囲と、読めない値の代わりにする値。
  const CUSTOM_LIMITS = {
    prepare: { min: 0, max: 600, initial: 10 },
    work: { min: 1, max: 3600, initial: 20 },
    rest: { min: 0, max: 3600, initial: 10 },
    rounds: { min: 1, max: 99, initial: 8 },
  };

  // 準備 → セット数ぶんの手順(間にセット間休憩。最後のセットのあとには入らない) → クールダウン。
  function expandMenus(data) {
    const phases = [];
    data.menus.forEach((menu, menuIndex) => {
      const menuName = data.routine ? menu.name : "";
      const add = (type, name, seconds, setIndex, extra) => {
        phases.push({
          type, name, seconds, setIndex, sets: menu.sets,
          menuIndex, menuCount: data.menus.length, menuName, ...extra,
        });
      };
      if (menu.prepare > 0) add("prepare", "", menu.prepare, 1);
      for (let set = 1; set <= menu.sets; set++) {
        for (const segment of menu.segments) {
          add(segment.type, segment.name, segment.seconds, set, segment.lang ? { lang: segment.lang } : {});
        }
        if (set < menu.sets && menu.restBetweenSets > 0) {
          add("rest", "", menu.restBetweenSets, set, { betweenSets: true });
        }
      }
      if (menu.cooldown > 0) add("cooldown", "", menu.cooldown, menu.sets);
    });
    return phases;
  }

  const totalSeconds = (phases) => phases.reduce((sum, phase) => sum + phase.seconds, 0);

  const typeLabel = (type) => TYPE_LABELS[type];

  // 「ゆっくり」「止める」のような名前の付いた休憩。空や「休憩」の休憩と、セット間休憩は、種類の名前で言う。
  const isNamedRest = (phase) => phase.type === "rest" && phase.name !== "" && phase.name !== TYPE_LABELS.rest;

  function stepName(phase) {
    if (phase.betweenSets) return "セット間休憩";
    return phase.name || TYPE_LABELS[phase.type];
  }

  function phaseStartText(phases, index) {
    const phase = phases[index];
    if (phase.type === "cooldown") return TYPE_LABELS.cooldown;
    if (phase.type === "work") return phase.name ? `アクション、${phase.name}` : TYPE_LABELS.work;
    const next = phases[index + 1];
    const restName = isNamedRest(phase) ? phase.name : "";
    // 言語の指定がある次の運動は、名前を日本語の声で読むことになるので、言わない。
    if (!next || next.type !== "work" || next.lang) return restName || TYPE_LABELS[phase.type];
    const name = next.name || TYPE_LABELS.work;
    if (phase.type === "prepare") return `準備、次は${next.setIndex}セットめの${name}`;
    if (next.setIndex === phase.setIndex) return `${restName || TYPE_LABELS.rest}、次は${name}`;
    // ステップの休憩でも、次の運動が別のセット(別のメニュー)なら、アプリはセット間休憩と読む。
    return `${restName || "セット間休憩"}、次は${next.setIndex}セットめの${name}`;
  }

  function announcement(phases, index) {
    const phase = phases[index];
    // 言語の指定があるステップは、名前だけをその言語で読む(1 つの発話に 2 つの言語を混ぜると読み違える)。
    if (phase.lang && phase.name && (phase.type === "work" || isNamedRest(phase))) {
      return { text: phase.name, lang: STEP_LANGS[phase.lang] || phase.lang };
    }
    let text = phaseStartText(phases, index);
    if (phase.menuName && (index === 0 || phases[index - 1].menuIndex !== phase.menuIndex)) {
      text = `${phase.menuName}。${text}`;
    }
    return { text, lang: VOICE_LANG };
  }

  // 利用者や時刻合わせで端末の時計がもどると、残り時間が増えたり手順がもどったりするので、もどった分を足して、
  // 前の値より小さくしない。performance.now は、端末が眠っていた間を数えないことがあるので使わない。
  function createClock(read = () => Date.now()) {
    let last = -Infinity;
    let offset = 0;
    return () => {
      const value = read() + offset;
      if (value < last) offset += last - value;
      else last = value;
      return last;
    };
  }

  // 時間は、呼ぶ側が渡す now(ミリ秒)と開始時刻の差で出す。間引かれて呼ばれても、ずれない。
  function createPlayer(phases) {
    const starts = [];
    let total = 0;
    for (const phase of phases) {
      starts.push(total);
      total += phase.seconds * 1000;
    }
    const end = (index) => starts[index] + phases[index].seconds * 1000;
    // 0 秒の手順には当たらない。total 以上なら -1。
    const indexAt = (ms) => phases.findIndex((_, index) => ms < end(index));
    const isReal = (index) => phases[index].seconds > 0;
    const firstReal = Math.max(phases.findIndex((_, index) => isReal(index)), 0);
    let lastReal = firstReal;
    phases.forEach((_, index) => {
      if (isReal(index)) lastReal = index;
    });

    let status = "idle";
    let startedAt = 0;
    let frozen = 0;
    let current = -1;
    let lastDigit = 0;

    const elapsed = (now) => (status === "running" ? now - startedAt : frozen);
    const digitAt = (index, ms) => Math.ceil((end(index) - ms) / 1000);

    function finish() {
      status = "done";
      frozen = total;
      return [{ type: "done" }];
    }

    function enter(index, ms) {
      current = index;
      // 手順が変わった回は、数える声を重ねない。
      lastDigit = digitAt(index, ms);
      return [{ type: "phase", index }];
    }

    function moveTo(index, now) {
      startedAt = now - starts[index];
      return enter(index, starts[index]);
    }

    return {
      status: () => status,

      start(now) {
        status = "running";
        startedAt = now;
        current = -1;
        return total === 0 ? finish() : enter(indexAt(0), 0);
      },

      tick(now) {
        if (status !== "running") return [];
        const ms = elapsed(now);
        if (ms >= total) return finish();
        const index = indexAt(ms);
        if (index !== current) return enter(index, ms);
        const digit = digitAt(index, ms);
        if (phases[index].seconds > NO_COUNTDOWN_UP_TO_SECONDS && digit <= COUNTDOWN_FROM && digit !== lastDigit) {
          lastDigit = digit;
          return [{ type: "countdown", seconds: digit }];
        }
        return [];
      },

      pause(now) {
        if (status !== "running") return;
        frozen = now - startedAt;
        status = "paused";
      },

      resume(now) {
        if (status !== "paused") return;
        startedAt = now - frozen;
        status = "running";
      },

      next(now) {
        if (status !== "running") return [];
        const index = indexAt(elapsed(now));
        const target = index < 0 ? -1 : phases.findIndex((_, i) => i > index && isReal(i));
        return target < 0 ? finish() : moveTo(target, now);
      },

      prev(now) {
        if (status !== "running") return [];
        let index = indexAt(elapsed(now));
        if (index < 0) index = lastReal;
        let target = index - 1;
        while (target >= 0 && !isReal(target)) target--;
        return moveTo(target < 0 ? index : target, now);
      },

      stop() {
        status = "idle";
        frozen = 0;
        current = -1;
      },

      snapshot(now) {
        if (status === "idle") {
          return {
            status, index: firstReal, remaining: phases.length ? phases[firstReal].seconds : 0,
            totalRemaining: total / 1000, progress: 0,
          };
        }
        const ms = status === "done" ? total : elapsed(now);
        const found = indexAt(ms);
        if (found < 0) return { status, index: lastReal, remaining: 0, totalRemaining: 0, progress: 1 };
        return {
          status, index: found, remaining: digitAt(found, ms),
          totalRemaining: Math.ceil((total - ms) / 1000), progress: ms / total,
        };
      },
    };
  }

  function formatClock(seconds) {
    const pad = (value) => String(value).padStart(2, "0");
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const rest = seconds % 60;
    return hours > 0 ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${minutes}:${pad(rest)}`;
  }

  function normalizeCustom(raw) {
    const values = {};
    for (const [field, limits] of Object.entries(CUSTOM_LIMITS)) {
      const text = String(raw[field] ?? "").trim();
      const number = Number(text);
      values[field] = text === "" || !Number.isFinite(number)
        ? limits.initial
        : Math.min(limits.max, Math.max(limits.min, Math.round(number)));
    }
    return values;
  }

  // 休憩は「セット間休憩」にする(アプリのやり方ページの設定と同じで、最後の運動のあとに休憩が残らない)。
  function customData(settings) {
    return {
      v: 1,
      routine: false,
      menus: [{
        name: "", sets: settings.rounds, prepare: settings.prepare,
        restBetweenSets: settings.rest, cooldown: 0,
        segments: [{ type: "work", name: "", seconds: settings.work }],
      }],
    };
  }

  // 端末の中で動く声(localService)を先に選ぶ。その中では、端末の標準の声。無ければ、同じ言語のほかの声。
  function chooseVoice(voices, lang) {
    const language = (tag) => String(tag).toLowerCase().split(/[-_]/)[0];
    const matching = voices.filter((voice) => language(voice.lang) === language(lang));
    const local = matching.filter((voice) => voice.localService === true);
    return local.find((voice) => voice.default === true) || local[0] || matching[0] || null;
  }

  const api = {
    CUSTOM_LIMITS, VOICE_LANG,
    announcement, chooseVoice, createClock, createPlayer, customData, expandMenus, formatClock,
    normalizeCustom, stepName, totalSeconds, typeLabel,
  };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.IntervalianTimerCore = api;
})(typeof self === "undefined" ? this : self);
