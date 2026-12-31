(function () {
  "use strict";

  var STORAGE_KEY = "sunsun_otoshidama_2027_v1";
  var SOUND_KEY = "sunsun_otoshidama_2027_sound";
  var ALLOWED_AMOUNTS = [10, 50, 100];
  // 引換コードはコイン数ごとに固定（受取制限はMilli Orbisアカウント側で行う想定）
  var CODE_BY_AMOUNT = {
    10: "MC27-COIN-0010",
    50: "MC27-COIN-0050",
    100: "MC27-COIN-0100"
  };

  var MESSAGES = [
    {
      no: "MESSAGE 01",
      tag: "真面目",
      title: "感謝",
      body: "昨年は仲良くしてくれて本当にありがとう！\n何気ない会話や日々の交流が、とても嬉しかったです。今年もたくさんお話しできたら嬉しいな！"
    },
    {
      no: "MESSAGE 02",
      tag: "真面目",
      title: "新年の願い",
      body: "あけましておめでとうございます！\n2027年があなたにとって、笑顔と幸せでいっぱいの素敵な一年になりますように！"
    },
    {
      no: "MESSAGE 03",
      tag: "真面目",
      title: "これからも",
      body: "昨年に引き続き、今年も仲良くしてくれたら嬉しいです！\n今年は去年以上に楽しい一年にしていきましょう！"
    },
    {
      no: "MESSAGE 04",
      tag: "真面目",
      title: "出会いへの感謝",
      body: "たくさんの人がいる中で、こうして繋がれたことに感謝！\n2027年も素敵なご縁が続きますように。"
    },
    {
      no: "MESSAGE 05",
      tag: "真面目",
      title: "応援",
      body: "新しい一年が始まりました！\n今年もお互いに自分らしく、いろんなことに挑戦していきましょう。素敵な一年になりますように！"
    },
    {
      no: "MESSAGE 06",
      tag: "真面目",
      title: "特別な感謝",
      body: "いつも交流してくれてありがとう！\nこうして新年の挨拶を届けられることを嬉しく思います。これからもどうぞよろしくお願いします！"
    },
    {
      no: "MESSAGE 07",
      tag: "ネタ",
      title: "政府非公認給付金",
      body: "おめでとうございます！\n政府からの給付金ではありません。すんすんからの給付金です。\nなお、返済義務はありません。大切にお受け取りください。"
    },
    {
      no: "MESSAGE 08",
      tag: "ネタ",
      title: "謎の任命",
      body: "あなたは2027年度、すんすん友好関係維持特別対象者に選ばれました。\nなお、辞退は基本的に受け付けておりません。"
    },
    {
      no: "MESSAGE 09",
      tag: "ネタ",
      title: "重大なお知らせ",
      body: "【重要】\nあなたのもとにMilli Coinが届きました。\nこれは重大な出来事です。関係各所への報告は不要です。"
    },
    {
      no: "MESSAGE 10",
      tag: "ネタ",
      title: "利用規約",
      body: "このお年玉を受け取ったことにより、2027年もすんすんと交流する可能性があります。\nあらかじめご了承ください。"
    }
  ];

  var startScreen = document.getElementById("screen-start");
  var resultScreen = document.getElementById("screen-result");
  var envelopeStage = document.getElementById("envelopeStage");
  var openBtn = document.getElementById("openBtn");
  var copyBtn = document.getElementById("copyBtn");
  var saveBtn = document.getElementById("saveBtn");
  var statusEl = document.getElementById("status");
  var storageNote = document.getElementById("storageNote");
  var amountEl = document.getElementById("amount");
  var messageNoEl = document.getElementById("messageNo");
  var messageTitleEl = document.getElementById("messageTitle");
  var messageBodyEl = document.getElementById("messageBody");
  var codeEl = document.getElementById("code");
  var fxCanvas = document.getElementById("fxCanvas");
  var imageSheet = document.getElementById("imageSheet");
  var sheetClose = document.getElementById("sheetClose");
  var cardPreview = document.getElementById("cardPreview");
  var downloadBtn = document.getElementById("downloadBtn");
  var shareBtn = document.getElementById("shareBtn");
  var sheetStatus = document.getElementById("sheetStatus");
  var soundToggle = document.getElementById("soundToggle");

  var currentRecord = null;
  var isOpening = false;
  var statusTimer = null;
  var previewUrl = null;
  var shareFile = null;
  var lastFocused = null;
  var audioCtx = null;
  var soundEnabled = true;

  function randomInt(max) {
    if (window.crypto && window.crypto.getRandomValues) {
      var limit = Math.floor(4294967296 / max) * max;
      var array = new Uint32Array(1);
      var value;
      do {
        window.crypto.getRandomValues(array);
        value = array[0];
      } while (value >= limit);
      return value % max;
    }
    return Math.floor(Math.random() * max);
  }

  function pickAmount() {
    var roll = randomInt(100);
    if (roll < 60) return 10;
    if (roll < 90) return 50;
    return 100;
  }

  function storageGet() {
    try {
      return window.localStorage.getItem(STORAGE_KEY);
    } catch (error) {
      return null;
    }
  }

  function storageSet(value) {
    try {
      window.localStorage.setItem(STORAGE_KEY, value);
      return true;
    } catch (error) {
      return false;
    }
  }

  function normalizeRecord(record) {
    if (!record || typeof record !== "object") return null;
    if (ALLOWED_AMOUNTS.indexOf(record.amount) === -1) return null;
    if (typeof record.messageIndex !== "number" || record.messageIndex % 1 !== 0) return null;
    if (record.messageIndex < 0 || record.messageIndex >= MESSAGES.length) return null;
    if (typeof record.issuedAt !== "string" || isNaN(new Date(record.issuedAt).getTime())) return null;
    return {
      amount: record.amount,
      messageIndex: record.messageIndex,
      code: CODE_BY_AMOUNT[record.amount],
      issuedAt: record.issuedAt
    };
  }

  function loadRecord() {
    var raw = storageGet();
    if (!raw) return null;
    try {
      var record = normalizeRecord(JSON.parse(raw));
      if (!record) return null;
      // 旧ランダムコードで保存されていた場合も固定コードに移行する
      if (raw !== JSON.stringify(record)) {
        storageSet(JSON.stringify(record));
      }
      return record;
    } catch (error) {
      return null;
    }
  }

  function createRecord() {
    var amount = pickAmount();
    return {
      amount: amount,
      messageIndex: randomInt(MESSAGES.length),
      code: CODE_BY_AMOUNT[amount],
      issuedAt: new Date().toISOString()
    };
  }

  function showStatus(message) {
    if (statusTimer) window.clearTimeout(statusTimer);
    statusEl.textContent = message;
    if (message) {
      statusTimer = window.setTimeout(function () {
        statusEl.textContent = "";
      }, 4000);
    }
  }

  function prefersReducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function haptic(pattern) {
    try {
      if (navigator.vibrate) navigator.vibrate(pattern);
    } catch (error) {
      /* unsupported */
    }
  }

  /* ---------- Sound effects ---------- */

  var OPEN_NOTES = [
    { freq: 523.25, at: 0, dur: 0.28 },
    { freq: 659.25, at: 0.12, dur: 0.3 },
    { freq: 783.99, at: 0.24, dur: 0.34 },
    { freq: 1046.5, at: 0.4, dur: 0.6 }
  ];
  var RESULT_NOTES = [
    { freq: 1318.51, at: 0, dur: 0.42 },
    { freq: 1567.98, at: 0.08, dur: 0.5 }
  ];

  function loadSoundPref() {
    try {
      return window.localStorage.getItem(SOUND_KEY) !== "0";
    } catch (error) {
      return true;
    }
  }

  function updateSoundToggle() {
    if (!soundToggle) return;
    soundToggle.textContent = soundEnabled ? "♪ 効果音 ON" : "♪ 効果音 OFF";
    soundToggle.setAttribute("aria-pressed", soundEnabled ? "true" : "false");
  }

  function getAudioContext() {
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    try {
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === "suspended" && audioCtx.resume) {
        audioCtx.resume().catch(function () {});
      }
      return audioCtx;
    } catch (error) {
      return null;
    }
  }

  function playChime(notes, type, volume) {
    if (!soundEnabled) return;
    var ctx = getAudioContext();
    if (!ctx) return;
    var base = ctx.currentTime + 0.01;
    notes.forEach(function (note) {
      try {
        var osc = ctx.createOscillator();
        var gain = ctx.createGain();
        var start = base + note.at;
        var end = start + note.dur;
        osc.type = type;
        osc.frequency.setValueAtTime(note.freq, start);
        gain.gain.setValueAtTime(0.0001, start);
        gain.gain.linearRampToValueAtTime(volume, start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, end);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(start);
        osc.stop(end + 0.03);
      } catch (error) {
        /* ignore audio failure */
      }
    });
  }

  /* ---------- Opening confetti ---------- */

  var fxParticles = [];
  var fxFrame = null;
  var fxDpr = 1;

  function resizeFxCanvas() {
    if (!fxCanvas) return;
    fxDpr = Math.min(window.devicePixelRatio || 1, 2);
    fxCanvas.width = Math.round(window.innerWidth * fxDpr);
    fxCanvas.height = Math.round(window.innerHeight * fxDpr);
  }

  function drawFxFrame(timestamp) {
    var ctx = fxCanvas.getContext("2d");
    if (!ctx) return;
    var dt = Math.min((timestamp - (drawFxFrame.last || timestamp)) / 1000, 0.05);
    drawFxFrame.last = timestamp;

    ctx.setTransform(fxDpr, 0, 0, fxDpr, 0, 0);
    ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);

    var alive = 0;
    fxParticles.forEach(function (p) {
      p.vy += p.gravity * dt;
      p.vx *= p.drag;
      p.vy *= p.drag;
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.rot += p.vr * dt;
      p.age += dt;

      if (p.age >= p.life || p.y > window.innerHeight + 40) return;
      alive += 1;

      var fadeStart = p.life - 0.45;
      var alpha = p.age > fadeStart ? Math.max(0, 1 - (p.age - fadeStart) / 0.45) : 1;

      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rot);

      if (p.kind === "coin") {
        var squash = Math.abs(Math.cos(p.spin));
        ctx.scale(Math.max(0.18, squash), 1);
        var coinGrad = ctx.createLinearGradient(-p.size, -p.size, p.size, p.size);
        coinGrad.addColorStop(0, "#fff3b8");
        coinGrad.addColorStop(0.55, "#dca94e");
        coinGrad.addColorStop(1, "#b17a25");
        ctx.fillStyle = coinGrad;
        ctx.beginPath();
        ctx.arc(0, 0, p.size, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#8d601d";
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.strokeStyle = "rgba(255, 248, 220, 0.75)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(0, 0, p.size * 0.62, 0, Math.PI * 2);
        ctx.stroke();
      } else {
        ctx.fillStyle = p.color;
        ctx.fillRect(-p.size * 0.55, -p.size * 0.28, p.size * 1.1, p.size * 0.56);
      }
      ctx.restore();
    });

    if (alive > 0) {
      fxFrame = window.requestAnimationFrame(drawFxFrame);
    } else {
      fxParticles = [];
      fxFrame = null;
      ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
    }
  }

  function burstConfetti(originEl, count) {
    if (!fxCanvas || prefersReducedMotion()) return;
    var rect = originEl.getBoundingClientRect();
    var originX = rect.left + rect.width / 2;
    var originY = rect.top + rect.height / 2;
    var colors = ["#b52b39", "#8e1725", "#e6c477", "#fff1c4", "#d3a04a"];

    resizeFxCanvas();

    for (var i = 0; i < count; i += 1) {
      var angle = (-Math.PI / 2) + (Math.random() - 0.5) * Math.PI * 1.25;
      var speed = 260 + Math.random() * 560;
      var isCoin = Math.random() < 0.4;
      fxParticles.push({
        kind: isCoin ? "coin" : "confetti",
        x: originX + (Math.random() - 0.5) * 50,
        y: originY + (Math.random() - 0.5) * 24,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed - 120,
        gravity: 900,
        drag: 0.988,
        rot: Math.random() * Math.PI * 2,
        vr: (Math.random() - 0.5) * 9,
        spin: Math.random() * Math.PI * 2,
        size: isCoin ? 7 + Math.random() * 8 : 7 + Math.random() * 9,
        color: colors[Math.floor(Math.random() * colors.length)],
        age: 0,
        life: 1.25 + Math.random() * 0.85
      });
    }

    if (fxFrame === null) {
      drawFxFrame.last = 0;
      fxFrame = window.requestAnimationFrame(drawFxFrame);
    }
  }

  function renderRecord(record, storageFailed, withSound) {
    var message = MESSAGES[record.messageIndex];

    amountEl.textContent = String(record.amount);
    messageNoEl.textContent = message.no;
    messageTitleEl.textContent = message.title;
    messageBodyEl.textContent = message.body;
    codeEl.textContent = record.code;
    storageNote.hidden = !storageFailed;

    startScreen.classList.add("hidden");
    resultScreen.classList.remove("hidden");
    resultScreen.focus({ preventScroll: true });
    window.scrollTo(0, 0);
    haptic(12);
    if (withSound) playChime(RESULT_NOTES, "sine", 0.035);
  }

  function startOpening() {
    if (isOpening) return;
    if (currentRecord) {
      renderRecord(currentRecord, false, false);
      return;
    }

    isOpening = true;
    haptic([14, 45, 22]);
    playChime(OPEN_NOTES, "triangle", 0.05);
    var record = createRecord();
    currentRecord = record;
    var stored = storageSet(JSON.stringify(record));

    openBtn.disabled = true;
    openBtn.textContent = "開封中…";
    envelopeStage.classList.add("is-opening");
    burstConfetti(document.getElementById("envelope"), 78);

    var reduced = prefersReducedMotion();
    var delay = reduced ? 120 : 1550;
    window.setTimeout(function () {
      renderRecord(record, !stored, true);
      if (!reduced) {
        burstConfetti(document.querySelector(".result-coin"), 34);
      }
      isOpening = false;
    }, delay);
  }

  function fallbackCopy(text) {
    var textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.className = "copy-helper";
    document.body.appendChild(textarea);
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    var copied = false;
    try {
      copied = document.execCommand("copy");
    } catch (error) {
      copied = false;
    }
    document.body.removeChild(textarea);
    return copied;
  }

  function copyCode() {
    if (!currentRecord) return;
    var code = currentRecord.code;
    haptic(8);

    function done(ok) {
      if (ok) {
        showStatus("コードをコピーしました！");
        copyBtn.textContent = "コピーしました！";
      } else {
        showStatus("コードを長押ししてコピーしてください。");
        copyBtn.textContent = "コードをコピー";
      }
      window.setTimeout(function () {
        copyBtn.textContent = "コードをコピー";
      }, 2500);
    }

    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(code).then(
        function () { done(true); },
        function () { done(fallbackCopy(code)); }
      );
    } else {
      done(fallbackCopy(code));
    }
  }

  /* ---------- Result image ---------- */

  function roundRect(ctx, x, y, width, height, radius) {
    var r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + width - r, y);
    ctx.quadraticCurveTo(x + width, y, x + width, y + r);
    ctx.lineTo(x + width, y + height - r);
    ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
    ctx.lineTo(x + r, y + height);
    ctx.quadraticCurveTo(x, y + height, x, y + height - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }

  function wrapText(ctx, text, maxWidth) {
    var lines = [];
    var paragraphs = text.split("\n");
    paragraphs.forEach(function (paragraph) {
      var line = "";
      var chars = Array.from(paragraph);
      chars.forEach(function (ch) {
        var candidate = line + ch;
        if (line && ctx.measureText(candidate).width > maxWidth) {
          lines.push(line);
          line = ch;
        } else {
          line = candidate;
        }
      });
      lines.push(line);
    });
    return lines;
  }

  function formatIssuedDate(iso) {
    var date = new Date(iso);
    if (isNaN(date.getTime())) return "";
    var y = date.getFullYear();
    var m = String(date.getMonth() + 1).padStart(2, "0");
    var d = String(date.getDate()).padStart(2, "0");
    return y + "/" + m + "/" + d;
  }

  function drawSeigaiha(ctx, W, H) {
    ctx.save();
    ctx.strokeStyle = "rgba(255, 228, 170, 0.16)";
    ctx.lineWidth = 3;
    var stepX = 88;
    var stepY = 44;
    for (var row = -1; row < Math.ceil(H / stepY) + 2; row += 1) {
      var offset = row % 2 === 0 ? 0 : stepX / 2;
      for (var col = -1; col < Math.ceil(W / stepX) + 2; col += 1) {
        var cx = col * stepX + offset;
        var cy = row * stepY + 30;
        for (var r = 44; r >= 12; r -= 11) {
          ctx.beginPath();
          ctx.arc(cx, cy, r, Math.PI, 0);
          ctx.stroke();
        }
      }
    }
    ctx.restore();
  }

  function drawDiamond(ctx, x, y, size, color) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(Math.PI / 4);
    ctx.fillStyle = color;
    ctx.fillRect(-size / 2, -size / 2, size, size);
    ctx.restore();
  }

  function drawStar(ctx, x, y, outer, inner, color) {
    ctx.save();
    ctx.fillStyle = color;
    ctx.beginPath();
    for (var i = 0; i < 8; i += 1) {
      var r = i % 2 === 0 ? outer : inner;
      var a = -Math.PI / 2 + (i * Math.PI) / 4;
      var px = x + Math.cos(a) * r;
      var py = y + Math.sin(a) * r;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  function drawCard(record) {
    var W = 1080;
    var H = 1350;
    var message = MESSAGES[record.messageIndex];
    var accent = "#b52b39";
    var accentDark = "#8e1725";
    var canvas = document.createElement("canvas");
    canvas.width = W;
    canvas.height = H;
    var ctx = canvas.getContext("2d");
    var sans = '"Hiragino Kaku Gothic ProN", "Hiragino Sans", "Yu Gothic", "Noto Sans JP", "Meiryo", sans-serif';
    var serif = '"Hiragino Mincho ProN", "Yu Mincho", "Noto Serif JP", Georgia, serif';
    var geo = 'Georgia, "Times New Roman", serif';
    var mono = 'ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace';

    // Deep red outer frame with seigaiha pattern
    var bg = ctx.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, "#a82030");
    bg.addColorStop(0.5, "#8e1725");
    bg.addColorStop(1, "#6c0f1b");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);
    drawSeigaiha(ctx, W, H);

    // Cream card body
    ctx.save();
    ctx.shadowColor = "rgba(40, 10, 10, 0.45)";
    ctx.shadowBlur = 38;
    ctx.shadowOffsetY = 14;
    roundRect(ctx, 36, 36, W - 72, H - 72, 44);
    var paper = ctx.createLinearGradient(0, 36, 0, H - 36);
    paper.addColorStop(0, "#fffdf7");
    paper.addColorStop(0.62, "#fff8e9");
    paper.addColorStop(1, "#f7e9d0");
    ctx.fillStyle = paper;
    ctx.fill();
    ctx.restore();

    roundRect(ctx, 36, 36, W - 72, H - 72, 44);
    ctx.strokeStyle = "#e6c477";
    ctx.lineWidth = 5;
    ctx.stroke();

    roundRect(ctx, 54, 54, W - 108, H - 108, 32);
    ctx.strokeStyle = "rgba(181, 43, 57, 0.35)";
    ctx.lineWidth = 2;
    ctx.stroke();

    // Soft glow behind coin
    var glow = ctx.createRadialGradient(W / 2, 190, 10, W / 2, 190, 250);
    glow.addColorStop(0, "rgba(255, 236, 178, 0.95)");
    glow.addColorStop(1, "rgba(255, 236, 178, 0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(W / 2, 190, 250, 0, Math.PI * 2);
    ctx.fill();

    // Corner ornaments
    [[94, 94], [W - 94, 94], [94, H - 94], [W - 94, H - 94]].forEach(function (p) {
      drawDiamond(ctx, p[0], p[1], 16, "#c99b4a");
      drawDiamond(ctx, p[0], p[1], 6, "#fff3c9");
    });
    drawStar(ctx, 150, 186, 14, 4, "#d9b46c");
    drawStar(ctx, W - 150, 186, 14, 4, "#d9b46c");

    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";

    // Header
    ctx.fillStyle = "#8a6b3d";
    ctx.font = "700 21px " + sans;
    ctx.fillText("A NEW YEAR GIFT FROM SUNSUN", W / 2, 116);

    var coinY = 190;
    ctx.save();
    ctx.shadowColor = "rgba(160, 105, 25, 0.45)";
    ctx.shadowBlur = 22;
    ctx.shadowOffsetY = 8;
    var coinGrad = ctx.createLinearGradient(W / 2 - 52, coinY - 52, W / 2 + 52, coinY + 52);
    coinGrad.addColorStop(0, "#fff4c8");
    coinGrad.addColorStop(0.58, "#d9a548");
    coinGrad.addColorStop(1, "#b27a24");
    ctx.fillStyle = coinGrad;
    ctx.beginPath();
    ctx.arc(W / 2, coinY, 52, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.strokeStyle = "#8d601d";
    ctx.lineWidth = 5;
    ctx.beginPath();
    ctx.arc(W / 2, coinY, 52, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = "rgba(255, 248, 220, 0.7)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(W / 2, coinY, 41, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = "#6b4112";
    ctx.font = "700 52px " + geo;
    ctx.fillText("M", W / 2, coinY + 18);

    ctx.fillStyle = "#8e1725";
    ctx.font = "700 78px " + geo;
    ctx.fillText("Milli Coin", W / 2, 326);

    ctx.fillStyle = "#5d4330";
    ctx.font = "600 34px " + serif;
    ctx.fillText("すんすん新春お年玉 2027", W / 2, 378);

    ctx.strokeStyle = "rgba(142, 23, 37, 0.28)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(330, 406);
    ctx.lineTo(500, 406);
    ctx.moveTo(580, 406);
    ctx.lineTo(750, 406);
    ctx.stroke();
    drawDiamond(ctx, W / 2, 406, 14, "#c99b4a");

    // Amount
    ctx.fillStyle = "#8a6b3d";
    ctx.font = "700 25px " + sans;
    ctx.fillText("あなたの Milli Coin", W / 2, 454);

    var amountGrad = ctx.createLinearGradient(0, 475, 0, 595);
    amountGrad.addColorStop(0, "#d49a38");
    amountGrad.addColorStop(0.55, "#b47a20");
    amountGrad.addColorStop(1, "#8f5f14");
    ctx.fillStyle = amountGrad;
    ctx.font = "700 150px " + geo;
    ctx.fillText(String(record.amount), W / 2, 592);

    ctx.fillStyle = "#80603a";
    ctx.font = "700 23px " + sans;
    ctx.fillText("M I L L I   C O I N", W / 2, 628);

    // Message card
    var cardX = 92;
    var cardY = 650;
    var cardW = W - 184;
    var cardH = 342;
    ctx.save();
    ctx.shadowColor = "rgba(120, 80, 30, 0.14)";
    ctx.shadowBlur = 18;
    ctx.shadowOffsetY = 6;
    roundRect(ctx, cardX, cardY, cardW, cardH, 26);
    ctx.fillStyle = "#fffdf7";
    ctx.fill();
    ctx.restore();
    roundRect(ctx, cardX, cardY, cardW, cardH, 26);
    ctx.strokeStyle = "#e6d2a7";
    ctx.lineWidth = 3;
    ctx.stroke();

    ctx.fillStyle = accent;
    roundRect(ctx, cardX + 28, cardY + 34, 8, 62, 4);
    ctx.fill();

    // Seal
    ctx.save();
    ctx.fillStyle = accent;
    roundRect(ctx, cardX + cardW - 92, cardY + 26, 58, 58, 12);
    ctx.fill();
    ctx.fillStyle = "#fff8ea";
    ctx.font = "700 32px " + serif;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("寿", cardX + cardW - 63, cardY + 56);
    ctx.restore();

    var innerX = cardX + 56;
    var innerW = cardW - 112;

    ctx.textAlign = "left";
    ctx.fillStyle = "#9a7a4c";
    ctx.font = "700 21px " + sans;
    ctx.fillText(message.no, innerX, cardY + 56);

    ctx.fillStyle = accentDark;
    ctx.font = "700 42px " + serif;
    ctx.fillText(message.title, innerX, cardY + 118);

    ctx.fillStyle = "#43322a";
    ctx.font = "400 28px " + sans;
    var lines = wrapText(ctx, message.body.replace(/\n/g, ""), innerW);
    var bodyTop = cardY + 170;
    var lineHeight = 42;
    lines.slice(0, 4).forEach(function (line, index) {
      ctx.fillText(line, innerX, bodyTop + index * lineHeight);
    });

    // Code card
    var codeY = 1010;
    var codeH = 160;
    roundRect(ctx, cardX, codeY, cardW, codeH, 24);
    ctx.fillStyle = "#f3e8d2";
    ctx.fill();
    ctx.strokeStyle = "#c9a15b";
    ctx.lineWidth = 3;
    ctx.setLineDash([12, 8]);
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.textAlign = "center";
    ctx.fillStyle = "#8a6b3d";
    ctx.font = "700 21px " + sans;
    ctx.fillText("YOUR REDEMPTION CODE", W / 2, codeY + 38);

    ctx.fillStyle = "#4b2c17";
    ctx.font = "700 52px " + mono;
    ctx.fillText(record.code, W / 2, codeY + 98);

    ctx.fillStyle = "#8a7864";
    ctx.font = "600 21px " + sans;
    ctx.fillText("発行日 " + formatIssuedDate(record.issuedAt), W / 2, codeY + 136);

    // Footer
    ctx.fillStyle = "#6f5a47";
    ctx.font = "600 23px " + sans;
    ctx.fillText("Milli Coinは後日引換予定です。現在はまだ引き換えできません。", W / 2, 1212);
    ctx.fillStyle = "#8a7864";
    ctx.font = "400 21px " + sans;
    ctx.fillText("引換コードは大切に保管してください。", W / 2, 1248);
    ctx.fillStyle = "#8a6b3d";
    ctx.font = "700 19px " + sans;
    ctx.fillText("2027 未年 ・ @SunSunmachi", W / 2, 1284);

    return canvas;
  }

  function canvasToBlob(canvas) {
    return new Promise(function (resolve, reject) {
      if (canvas.toBlob) {
        canvas.toBlob(function (blob) {
          if (blob) resolve(blob);
          else reject(new Error("toBlob failed"));
        }, "image/png");
      } else {
        reject(new Error("toBlob unsupported"));
      }
    });
  }

  function dataUrlToBlob(dataUrl) {
    var parts = dataUrl.split(",");
    var byteString = window.atob(parts[1]);
    var array = new Uint8Array(byteString.length);
    for (var i = 0; i < byteString.length; i += 1) {
      array[i] = byteString.charCodeAt(i);
    }
    return new Blob([array], { type: "image/png" });
  }

  function prepareShareFile(blob, filename) {
    shareFile = null;
    shareBtn.hidden = true;
    if (!navigator.share || !navigator.canShare || typeof File !== "function") return;
    try {
      var file = new File([blob], filename, { type: "image/png" });
      if (navigator.canShare({ files: [file] })) {
        shareFile = file;
        shareBtn.hidden = false;
      }
    } catch (error) {
      shareFile = null;
      shareBtn.hidden = true;
    }
  }

  function openImageSheet(blob, filename) {
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    previewUrl = URL.createObjectURL(blob);
    cardPreview.src = previewUrl;
    downloadBtn.href = previewUrl;
    downloadBtn.download = filename;
    sheetStatus.textContent = "";
    prepareShareFile(blob, filename);

    lastFocused = document.activeElement;
    imageSheet.classList.remove("hidden");
    document.body.classList.add("sheet-open");
    sheetClose.focus({ preventScroll: true });
  }

  function closeImageSheet() {
    if (imageSheet.classList.contains("hidden")) return;
    imageSheet.classList.add("hidden");
    document.body.classList.remove("sheet-open");
    cardPreview.removeAttribute("src");
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    shareFile = null;
    shareBtn.hidden = true;
    sheetStatus.textContent = "";
    if (lastFocused && typeof lastFocused.focus === "function") {
      lastFocused.focus({ preventScroll: true });
    }
  }

  function handleSheetKeydown(event) {
    if (imageSheet.classList.contains("hidden")) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeImageSheet();
      return;
    }
    if (event.key !== "Tab") return;

    var focusable = Array.prototype.slice.call(
      imageSheet.querySelectorAll("a[href], button:not([disabled]):not([hidden])")
    );
    if (!focusable.length) return;
    var first = focusable[0];
    var last = focusable[focusable.length - 1];

    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function saveImage() {
    if (!currentRecord) return;
    haptic(10);
    saveBtn.disabled = true;
    showStatus("画像カードを作成しています…");

    window.setTimeout(function () {
      try {
        var canvas = drawCard(currentRecord);
        var filename = "sunsun-otoshidama-2027-" + currentRecord.code + ".png";
        var blobPromise = canvasToBlob(canvas).catch(function () {
          return dataUrlToBlob(canvas.toDataURL("image/png"));
        });
        blobPromise.then(function (blob) {
          saveBtn.disabled = false;
          showStatus("");
          openImageSheet(blob, filename);
        }).catch(function () {
          saveBtn.disabled = false;
          showStatus("画像を保存できませんでした。スクリーンショットで保存してください。");
        });
      } catch (error) {
        saveBtn.disabled = false;
        showStatus("画像を保存できませんでした。スクリーンショットで保存してください。");
      }
    }, 30);
  }

  function shareImage() {
    if (!shareFile) return;
    haptic(8);
    navigator.share({
      files: [shareFile],
      title: "すんすん新春お年玉 2027"
    }).then(function () {
      sheetStatus.textContent = "共有しました！";
    }).catch(function (error) {
      if (error && error.name === "AbortError") return;
      sheetStatus.textContent = "共有できませんでした。画像を保存して送ってください。";
    });
  }

  soundEnabled = loadSoundPref();
  updateSoundToggle();
  if (soundToggle) {
    soundToggle.addEventListener("click", function () {
      soundEnabled = !soundEnabled;
      try {
        window.localStorage.setItem(SOUND_KEY, soundEnabled ? "1" : "0");
      } catch (error) {
        /* ignore storage failure */
      }
      updateSoundToggle();
      haptic(6);
      if (soundEnabled) {
        playChime([{ freq: 880, at: 0, dur: 0.12 }], "sine", 0.03);
      }
    });
  }

  openBtn.addEventListener("click", startOpening);
  envelopeStage.addEventListener("click", startOpening);
  copyBtn.addEventListener("click", copyCode);
  saveBtn.addEventListener("click", saveImage);
  sheetClose.addEventListener("click", closeImageSheet);
  imageSheet.addEventListener("click", function (event) {
    if (event.target === imageSheet) closeImageSheet();
  });
  document.addEventListener("keydown", handleSheetKeydown);
  downloadBtn.addEventListener("click", function () {
    haptic(8);
    sheetStatus.textContent = "保存を開始しました。保存先をご確認ください。";
  });
  shareBtn.addEventListener("click", shareImage);
  window.addEventListener("resize", function () {
    if (fxFrame !== null) resizeFxCanvas();
  });

  var savedRecord = loadRecord();
  if (savedRecord) {
    currentRecord = savedRecord;
    renderRecord(savedRecord, false, false);
  }
})();
