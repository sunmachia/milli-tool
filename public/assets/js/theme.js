(function () {
  'use strict';

  var STORAGE_KEY = 'sunsun-theme';
  var root = document.documentElement;

  function readStored() {
    try {
      var value = window.localStorage.getItem(STORAGE_KEY);
      return value === 'dark' || value === 'light' ? value : 'light';
    } catch (err) {
      return 'light';
    }
  }

  function writeStored(theme) {
    try {
      window.localStorage.setItem(STORAGE_KEY, theme);
    } catch (err) {
      /* localStorage が使えない環境では、その場の切替のみ有効 */
    }
  }

  function syncMeta(theme) {
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute('content', theme === 'dark' ? '#0f1115' : '#fbfaff');
    }
  }

  function syncButtons(theme) {
    var buttons = document.querySelectorAll('[data-theme-toggle]');
    var isDark = theme === 'dark';
    var label = isDark ? 'ライトモードに切り替え' : 'ダークモードに切り替え';
    for (var i = 0; i < buttons.length; i++) {
      var btn = buttons[i];
      var text = btn.querySelector('.theme-toggle-label');
      if (text) text.textContent = isDark ? 'ライト' : 'ダーク';
      btn.setAttribute('aria-label', label);
      btn.setAttribute('title', label);
    }
  }

  function applyTheme(theme) {
    if (theme === 'dark') {
      root.setAttribute('data-theme', 'dark');
    } else {
      root.removeAttribute('data-theme');
    }
    syncMeta(theme);
    syncButtons(theme);
  }

  var current = readStored();
  applyTheme(current);

  document.addEventListener('DOMContentLoaded', function () {
    var buttons = document.querySelectorAll('[data-theme-toggle]');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].addEventListener('click', function () {
        current = current === 'dark' ? 'light' : 'dark';
        writeStored(current);
        applyTheme(current);
      });
    }
    applyTheme(current);
  });

  window.addEventListener('storage', function (event) {
    if (event.key === STORAGE_KEY) {
      current = event.newValue === 'dark' ? 'dark' : 'light';
      applyTheme(current);
    }
  });
})();
