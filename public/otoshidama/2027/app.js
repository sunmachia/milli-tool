(function () {
  "use strict";

  var STORAGE_KEY = "sunsun_otoshidama_2027_v1";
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
  var messageTagEl = document.getElementById("messageTag");
  var messageTitleEl = document.getElementById("messageTitle");
  var messageBodyEl = document.getElementById("messageBody");
  var codeEl = document.getElementById("code");

  var currentRecord = null;
  var isOpening = false;
  var statusTimer = null;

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

  function renderRecord(record, storageFailed) {
    var message = MESSAGES[record.messageIndex];

    amountEl.textContent = String(record.amount);
    messageNoEl.textContent = message.no;
    messageTagEl.textContent = message.tag;
    messageTagEl.classList.toggle("is-joke", message.tag === "ネタ");
    messageTitleEl.textContent = message.title;
    messageBodyEl.textContent = message.body;
    codeEl.textContent = record.code;
    storageNote.hidden = !storageFailed;

    startScreen.classList.add("hidden");
    resultScreen.classList.remove("hidden");
    resultScreen.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }

  function startOpening() {
    if (isOpening) return;
    if (currentRecord) {
      renderRecord(currentRecord, false);
      return;
    }

    isOpening = true;
    var record = createRecord();
    currentRecord = record;
    var stored = storageSet(JSON.stringify(record));

    openBtn.disabled = true;
    openBtn.textContent = "開封中…";
    envelopeStage.classList.add("is-opening");

    var delay = prefersReducedMotion() ? 120 : 1550;
    window.setTimeout(function () {
      renderRecord(record, !stored);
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

  function drawCard(record) {
    var W = 1080;
    var H = 1350;
    var message = MESSAGES[record.messageIndex];
    var canvas = document.createElement("canvas");
    canvas.width = W;
    canvas.height = H;
    var ctx = canvas.getContext("2d");
    var sans = '"Hiragino Kaku Gothic ProN", "Hiragino Sans", "Yu Gothic", "Noto Sans JP", "Meiryo", sans-serif';
    var serif = '"Hiragino Mincho ProN", "Yu Mincho", "Noto Serif JP", Georgia, serif';
    var geo = 'Georgia, "Times New Roman", serif';
    var mono = 'ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace';

    // Background
    var bg = ctx.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, "#fff8e8");
    bg.addColorStop(0.55, "#f8ebd2");
    bg.addColorStop(1, "#ecd3ae");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    // Decorative circles
    ctx.save();
    ctx.globalAlpha = 0.5;
    var glow = ctx.createRadialGradient(90, 80, 10, 90, 80, 340);
    glow.addColorStop(0, "rgba(255, 241, 196, 0.95)");
    glow.addColorStop(1, "rgba(255, 241, 196, 0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(90, 80, 340, 0, Math.PI * 2);
    ctx.fill();

    ctx.globalAlpha = 0.35;
    var redGlow = ctx.createRadialGradient(1040, 1330, 20, 1040, 1330, 420);
    redGlow.addColorStop(0, "rgba(181, 43, 57, 0.35)");
    redGlow.addColorStop(1, "rgba(181, 43, 57, 0)");
    ctx.fillStyle = redGlow;
    ctx.beginPath();
    ctx.arc(1040, 1330, 420, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Frame
    ctx.strokeStyle = "#d9b46c";
    ctx.lineWidth = 4;
    roundRect(ctx, 34, 34, W - 68, H - 68, 42);
    ctx.stroke();
    ctx.strokeStyle = "rgba(181, 43, 57, 0.45)";
    ctx.lineWidth = 2;
    roundRect(ctx, 48, 48, W - 96, H - 96, 32);
    ctx.stroke();

    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";

    // Header
    ctx.fillStyle = "#8a6b3d";
    ctx.font = '700 22px ' + sans;
    ctx.fillText("A NEW YEAR GIFT FROM SUNSUN", W / 2, 108);

    var coinY = 178;
    var coinGrad = ctx.createLinearGradient(W / 2 - 48, coinY - 48, W / 2 + 48, coinY + 48);
    coinGrad.addColorStop(0, "#fff4c8");
    coinGrad.addColorStop(0.58, "#d9a548");
    coinGrad.addColorStop(1, "#b27a24");
    ctx.fillStyle = coinGrad;
    ctx.beginPath();
    ctx.arc(W / 2, coinY, 48, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#8d601d";
    ctx.lineWidth = 5;
    ctx.stroke();
    ctx.strokeStyle = "rgba(255, 248, 220, 0.65)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(W / 2, coinY, 38, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = "#6b4112";
    ctx.font = "700 48px " + geo;
    ctx.fillText("M", W / 2, coinY + 17);

    ctx.fillStyle = "#8e1725";
    ctx.font = "700 76px " + geo;
    ctx.fillText("Milli Coin", W / 2, 296);

    ctx.fillStyle = "#5d4330";
    ctx.font = "600 34px " + serif;
    ctx.fillText("すんすん新春お年玉 2027", W / 2, 354);

    // Divider
    ctx.strokeStyle = "rgba(181, 43, 57, 0.35)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(390, 382);
    ctx.lineTo(690, 382);
    ctx.stroke();

    // Amount
    ctx.fillStyle = "#8a6b3d";
    ctx.font = "700 26px " + sans;
    ctx.fillText("あなたの Milli Coin", W / 2, 432);

    ctx.fillStyle = "#b47a20";
    ctx.font = "700 148px " + geo;
    ctx.fillText(String(record.amount), W / 2, 566);

    ctx.fillStyle = "#80603a";
    ctx.font = "700 24px " + sans;
    ctx.fillText("M I L L I   C O I N", W / 2, 608);

    // Message card
    var cardX = 84;
    var cardW = W - 168;
    roundRect(ctx, cardX, 644, cardW, 384, 26);
    ctx.fillStyle = "rgba(255, 252, 244, 0.92)";
    ctx.fill();
    ctx.strokeStyle = "#e6d2a7";
    ctx.lineWidth = 3;
    ctx.stroke();

    // Accent bar
    ctx.fillStyle = "#b52b39";
    roundRect(ctx, cardX + 34, 644, 120, 6, 3);
    ctx.fill();

    var innerX = cardX + 38;
    var innerW = cardW - 76;

    ctx.textAlign = "left";
    ctx.fillStyle = "#9a7a4c";
    ctx.font = "700 22px " + sans;
    ctx.fillText(message.no + " ／ " + (message.tag === "ネタ" ? "ちょっとふざけたメッセージ" : "真面目なメッセージ"), innerX, 700);

    ctx.fillStyle = "#8e1725";
    ctx.font = "700 42px " + serif;
    ctx.fillText(message.title, innerX, 756);

    ctx.fillStyle = "#43322a";
    ctx.font = "400 30px " + sans;
    var bodyText = message.body.replace(/\n/g, "");
    var lines = wrapText(ctx, bodyText, innerW);
    var lineHeight = 44;
    var bodyTop = 808;
    lines.slice(0, 5).forEach(function (line, index) {
      ctx.fillText(line, innerX, bodyTop + index * lineHeight);
    });

    // Code card
    roundRect(ctx, 84, 1052, W - 168, 176, 24);
    ctx.fillStyle = "#f3e8d2";
    ctx.fill();
    ctx.strokeStyle = "#d3b374";
    ctx.lineWidth = 3;
    ctx.setLineDash([12, 8]);
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.textAlign = "center";
    ctx.fillStyle = "#8a6b3d";
    ctx.font = "700 22px " + sans;
    ctx.fillText("YOUR REDEMPTION CODE", W / 2, 1098);

    ctx.fillStyle = "#4b2c17";
    ctx.font = "700 52px " + mono;
    ctx.fillText(record.code, W / 2, 1166);

    ctx.fillStyle = "#8a7864";
    ctx.font = "600 22px " + sans;
    ctx.fillText("発行日 " + formatIssuedDate(record.issuedAt), W / 2, 1204);

    // Footer
    ctx.fillStyle = "#6f5a47";
    ctx.font = "600 25px " + sans;
    ctx.fillText("Milli Coinは後日引換予定です。現在はまだ引き換えできません。", W / 2, 1280);
    ctx.fillStyle = "#8a7864";
    ctx.font = "400 22px " + sans;
    ctx.fillText("引換コードは大切に保管してください。", W / 2, 1316);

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

  function triggerDownload(blob, filename) {
    var url = URL.createObjectURL(blob);
    var link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 5000);
  }

  function saveImage() {
    if (!currentRecord) return;
    saveBtn.disabled = true;
    showStatus("画像を作成しています…");

    window.setTimeout(function () {
      try {
        var canvas = drawCard(currentRecord);
        var filename = "sunsun-otoshidama-2027-" + currentRecord.code + ".png";
        var blobPromise = canvasToBlob(canvas).catch(function () {
          return dataUrlToBlob(canvas.toDataURL("image/png"));
        });
        blobPromise.then(function (blob) {
          triggerDownload(blob, filename);
          saveBtn.disabled = false;
          showStatus("画像を保存しました。保存先をご確認ください。");
        }).catch(function () {
          saveBtn.disabled = false;
          showStatus("画像を保存できませんでした。スクリーンショットで保存してください。");
        });
      } catch (error) {
        saveBtn.disabled = false;
        showStatus("画像を保存できませんでした。スクリーンショットで保存してください。");
      }
    }, 40);
  }

  openBtn.addEventListener("click", startOpening);
  envelopeStage.addEventListener("click", startOpening);
  copyBtn.addEventListener("click", copyCode);
  saveBtn.addEventListener("click", saveImage);

  var savedRecord = loadRecord();
  if (savedRecord) {
    currentRecord = savedRecord;
    renderRecord(savedRecord, false);
  }
})();
