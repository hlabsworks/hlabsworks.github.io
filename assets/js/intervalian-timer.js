// ブラウザーで使うタイマーの画面(layouts/_shortcodes/intervalian-timer.html)。計算は intervalian-timer-core.js。
// 外への通信も、端末への保存もしない。
(function () {
  "use strict";

  const core = window.IntervalianTimerCore;
  if (!core) return;

  const TICK_MS = 200;
  // 一度も読み始めの知らせが来ないまま、最後の speak() からこの時間がたてば、声が使えないとみなす。
  const SPEECH_START_TIMEOUT_MS = 3000;
  // Chrome と WebKit は、読み上げ中に cancel() した直後の speak() を、声を出さずに捨てることがあるので、間をあける。
  const CANCEL_GAP_MS = 120;
  const PRIMARY_LABELS = { idle: "開始", running: "一時停止", paused: "再開", done: "もう一度" };

  function setText(element, text) {
    if (element.textContent !== text) element.textContent = text;
  }

  function setup(root) {
    const find = (name) => root.querySelector(`[data-itimer-${name}]`);
    let data;
    try {
      data = JSON.parse(root.querySelector("script[data-itimer-data]").textContent);
    } catch (_) {
      root.hidden = true;
      return;
    }
    const els = {
      type: find("type"), set: find("set"), routine: find("routine"), name: find("name"), time: find("time"),
      upcoming: find("upcoming"), progress: find("progress"), bar: find("bar"), total: find("total"),
      message: find("message"), live: find("live"),
    };
    const buttons = {};
    root.querySelectorAll("[data-itimer-action]").forEach((button) => {
      buttons[button.dataset.itimerAction] = button;
    });

    let phases = [];
    let player = null;
    let voiceOn = true;
    let useTones = false;
    let interval = 0;
    let lock = null;
    let locking = false;
    let audio = null;
    // 読み終わるまで参照を持つ(途中で捨てられると、失敗の知らせが来ないことがある)。
    let utterance = null;
    let speechStarted = false;
    let silenceCheck = 0;
    let hasSpoken = false;
    // 間をあけて読むのを待っている言葉のタイマー。
    let queued = 0;
    let cancelledAt = -Infinity;
    const clock = core.createClock();
    let selection = () => {};
    // 自由に決める入力の値を直して見せる(タイマーのページだけ)。
    let commitFields = () => {};

    const synth = window.speechSynthesis;
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    // 声の一覧は、最初に聞かれてから読み込まれるブラウザーがある。開始の最初の言葉で選べるように、先に聞いておく。
    if (synth) synth.getVoices();

    // iPhone の Safari は、利用者の操作の中で resume しないと音が出ない。
    function unlockAudio() {
      if (!AudioContextClass) return;
      audio = audio || new AudioContextClass();
      if (audio.state !== "running") audio.resume().catch(() => {});
    }

    function tone(frequency, seconds, delay = 0) {
      if (!audio) return;
      const start = audio.currentTime + delay;
      const oscillator = audio.createOscillator();
      const gain = audio.createGain();
      oscillator.frequency.value = frequency;
      gain.gain.value = 0.25;
      oscillator.connect(gain);
      gain.connect(audio.destination);
      oscillator.start(start);
      oscillator.stop(start + seconds);
    }

    function phaseTone(index) {
      tone(phases[index].type === "work" ? 880 : 660, 0.25);
    }

    // 読みかけの声と、これからの声(間をあけて待っている言葉、始まらないときの切り替え)をやめる。
    function quiet() {
      clearTimeout(queued);
      queued = 0;
      clearTimeout(silenceCheck);
      silenceCheck = 0;
      if (!synth) return;
      if (synth.speaking || synth.pending) cancelledAt = clock();
      synth.cancel();
    }

    function fallBack() {
      if (!useTones) {
        useTones = true;
        quiet();
        setText(els.message, audio ? "声が使えないため、合図の音で知らせます" : "声と合図の音が使えません");
      }
      return false;
    }

    // 声の一覧があっても、何も知らせずに読まないことがある。一度でも読み始めたあとは、待たない。
    function watchSilence() {
      if (speechStarted) return;
      clearTimeout(silenceCheck);
      silenceCheck = setTimeout(() => {
        silenceCheck = 0;
        if (speechStarted) return;
        fallBack();
        phaseTone(player.snapshot(clock()).index);
      }, SPEECH_START_TIMEOUT_MS);
    }

    // 声で言えたときは true。使えないときは合図の音に切り替えて false。
    function speak(text, lang) {
      if (useTones) return false;
      if (!synth || !window.SpeechSynthesisUtterance) return fallBack();
      const voices = synth.getVoices();
      // 一覧がまだ空なのは読み込み中のことがある。空でないのに日本語が無いときだけ、使えないとする。
      if (voices.length && !core.chooseVoice(voices, core.VOICE_LANG)) return fallBack();
      utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = lang;
      const voice = core.chooseVoice(voices, lang);
      if (voice) utterance.voice = voice;
      utterance.onstart = () => {
        speechStarted = true;
      };
      utterance.onerror = (event) => {
        // 自分で止めたとき(cancel)の知らせは、失敗ではない。
        if (event.error !== "interrupted" && event.error !== "canceled") fallBack();
      };
      if (synth.speaking || synth.pending) {
        synth.cancel();
        cancelledAt = clock();
      }
      clearTimeout(queued);
      queued = 0;
      const say = () => {
        queued = 0;
        hasSpoken = true;
        synth.speak(utterance);
        watchSilence();
      };
      // 最初の言葉は待たせず、タップの中で言う(iPhone の Safari のため)。
      const wait = hasSpoken ? cancelledAt + CANCEL_GAP_MS - clock() : 0;
      if (wait > 0) queued = setTimeout(say, wait);
      else say();
      return true;
    }

    async function holdScreen() {
      if (!navigator.wakeLock || lock || locking || document.visibilityState !== "visible") return;
      locking = true;
      try {
        const sentinel = await navigator.wakeLock.request("screen");
        if (player.status() !== "running") {
          sentinel.release();
          return;
        }
        lock = sentinel;
        sentinel.addEventListener("release", () => {
          if (lock === sentinel) lock = null;
        });
      } catch (_) {
        // 省電力の設定などで断られても、タイマーは動くので、何も出さない。
      } finally {
        locking = false;
      }
    }

    function releaseScreen() {
      if (!lock) return;
      lock.release().catch(() => {});
      lock = null;
    }

    function upcomingName(index) {
      const next = phases.slice(index + 1).find((phase) => phase.seconds > 0);
      return next ? core.stepName(next) : "終了";
    }

    function render() {
      const view = player.snapshot(clock());
      const phase = phases[view.index];
      const busy = view.status === "running" || view.status === "paused";
      root.dataset.state = view.status;
      root.dataset.type = phase.type;
      setText(els.type, core.typeLabel(phase.type));
      setText(els.set, `セット ${phase.setIndex} / ${phase.sets}`);
      if (phase.menuName) {
        setText(els.routine, `メニュー ${phase.menuIndex + 1} / ${phase.menuCount}・${phase.menuName}`);
      }
      setText(els.name, core.stepName(phase));
      if (phase.lang) els.name.setAttribute("lang", phase.lang);
      else els.name.removeAttribute("lang");
      setText(els.time, core.formatClock(view.remaining));
      setText(els.upcoming, `次は ${upcomingName(view.index)}`);
      setText(els.total, core.formatClock(view.totalRemaining));
      els.bar.style.width = `${view.progress * 100}%`;
      els.progress.setAttribute("aria-valuenow", String(Math.floor(view.progress * 100)));
      setText(buttons.primary, PRIMARY_LABELS[view.status]);
      buttons.prev.disabled = view.status !== "running";
      buttons.next.disabled = view.status !== "running";
      buttons.stop.disabled = view.status === "idle";
      selection(busy);
    }

    function announcePhase(index) {
      const { text, lang } = core.announcement(phases, index);
      const spoken = voiceOn && speak(text, lang);
      if (voiceOn && !spoken) phaseTone(index);
      // 声で伝えないときだけ、読み上げソフトに手順の変化を知らせる(二重に話さない)。
      els.live.textContent = spoken ? "" : `${core.stepName(phases[index])}、次は${upcomingName(index)}`;
    }

    function handle(events) {
      for (const event of events) {
        if (event.type === "phase") {
          announcePhase(event.index);
        } else if (event.type === "countdown") {
          if (voiceOn && !speak(String(event.seconds), core.VOICE_LANG)) tone(1047, 0.1);
        } else {
          stopTicking();
          releaseScreen();
          // アプリは終わりに何も読み上げないので、ここも声では言わない。
          if (voiceOn && useTones) {
            tone(880, 0.15);
            tone(1175, 0.3, 0.2);
          }
          els.live.textContent = "おつかれさまでした";
        }
      }
      render();
    }

    function tick() {
      handle(player.tick(clock()));
    }

    function stopTicking() {
      clearInterval(interval);
      interval = 0;
    }

    function startTicking() {
      stopTicking();
      interval = setInterval(tick, TICK_MS);
    }

    function load(menuData) {
      phases = core.expandMenus(menuData);
      player = core.createPlayer(phases);
      els.routine.hidden = !menuData.routine;
      els.live.textContent = "";
      render();
    }

    const actions = {
      primary() {
        const status = player.status();
        if (status === "running") {
          player.pause(clock());
          stopTicking();
          releaseScreen();
          quiet();
          render();
        } else if (status === "paused") {
          player.resume(clock());
          startTicking();
          holdScreen();
          // まだ一度も話していなければ、このタップの中で言う(iPhone の Safari は、最初の言葉がタップの中でないと話さない)。
          if (voiceOn && !hasSpoken && !useTones) announcePhase(player.snapshot(clock()).index);
          render();
        } else {
          // 入力欄から移らないまま開始しても、範囲外の値は直して見せる。
          commitFields();
          // 開始(もう一度も)。iPhone の Safari のため、最初の言葉はこのタップの中で言う。
          const events = player.start(clock());
          startTicking();
          holdScreen();
          handle(events);
        }
      },
      prev() {
        handle(player.prev(clock()));
      },
      next() {
        const events = player.next(clock());
        // 自分で飛ばして終わったときは、読みかけの声を止める。時間どおりに終わるときは、最後の「1」を切らない。
        if (player.status() === "done") quiet();
        handle(events);
      },
      stop() {
        player.stop();
        stopTicking();
        releaseScreen();
        quiet();
        els.live.textContent = "";
        render();
      },
      voice() {
        voiceOn = !voiceOn;
        setText(buttons.voice, voiceOn ? "声：オン" : "声：オフ");
        if (!voiceOn) {
          quiet();
        } else if (player.status() === "running") {
          const { text, lang } = core.announcement(phases, player.snapshot(clock()).index);
          speak(text, lang);
        }
      },
    };

    // タイマーのページ: よく使う設定と、自由に決める入力。
    function setupSelector() {
      const presetButtons = root.querySelectorAll("[data-itimer-preset]");
      const form = find("custom");
      const menuLink = find("menu");
      const length = find("length");
      const fields = Object.keys(core.CUSTOM_LIMITS).map((name) => form.elements.namedItem(name));
      const readCustom = () =>
        core.normalizeCustom(Object.fromEntries(fields.map((input) => [input.name, input.value])));

      fields.forEach((input) => {
        const limits = core.CUSTOM_LIMITS[input.name];
        input.min = limits.min;
        input.max = limits.max;
        input.value = limits.initial;
      });
      selection = (busy) => {
        presetButtons.forEach((button) => {
          button.disabled = busy;
        });
        fields.forEach((input) => {
          input.disabled = busy;
        });
      };

      function select(key) {
        root.dataset.mode = key === "custom" ? "custom" : "preset";
        presetButtons.forEach((button) => {
          button.setAttribute("aria-pressed", String(button.dataset.itimerPreset === key));
        });
        if (key === "custom") {
          load(core.customData(readCustom()));
          return;
        }
        const preset = data.presets.find((candidate) => candidate.key === key);
        menuLink.setAttribute("href", preset.menuUrl);
        setText(menuLink, preset.menuName);
        setText(length, preset.total);
        load(preset.data);
      }

      presetButtons.forEach((button) => {
        button.addEventListener("click", () => select(button.dataset.itimerPreset));
      });
      form.addEventListener("submit", (event) => event.preventDefault());
      // 打っている途中は入力欄を書き換えず、確定(change)したときに、範囲外の値を直して見せる。
      form.addEventListener("input", () => load(core.customData(readCustom())));
      const writeBack = () => {
        const values = readCustom();
        fields.forEach((input) => {
          input.value = values[input.name];
        });
        load(core.customData(values));
      };
      form.addEventListener("change", writeBack);
      commitFields = () => {
        if (root.dataset.mode === "custom") writeBack();
      };
      select(data.presets[0].key);
    }

    Object.entries(actions).forEach(([name, action]) => {
      buttons[name].addEventListener("click", () => {
        unlockAudio();
        action();
      });
    });
    if (data.presets) setupSelector();
    else load(data);
    buttons.primary.disabled = false;
    buttons.voice.disabled = false;

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState !== "visible" || player.status() !== "running") return;
      tick();
      holdScreen();
    });
    window.addEventListener("pagehide", quiet);
  }

  document.querySelectorAll("[data-itimer]").forEach(setup);
})();
