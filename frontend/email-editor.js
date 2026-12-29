// Address editor of the admin menu: a list of guests with a language each, and the icons it and the menu share.
// The languages come from the server (one template file each) through setLangs().

(function () {
  // Paths from lucide-static v1.96.0 (https://lucide.dev, ISC License, Copyright (c) 2026 Lucide Icons and Contributors)
  var ICONS = {
    plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
    trash: '<path d="M10 11v6"/><path d="M14 11v6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M3 6h18"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    send: '<path d="M10.03 15.76a3 3 0 0 0-1.8-1.8l-5.71-2.08a1 1 0 0 1 .1-1.8l17-7a1 1 0 0 1 1.3 1.3l-7 17a1 1 0 0 1-1.86-.04z"/><path d="M20.7 3.3 9.34 14.66"/>',
    resend: '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    alert: '<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>',
    clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  };
  var LANGS = [];
  var DEFAULT_LANG = 'en';

  var EMAIL_RE = /^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$/;

  function icon(name, size) {
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="'
      + size + '" height="' + size + '" aria-hidden="true">' + ICONS[name] + '</svg>';
  }

  // Fill a language select with the server's languages and pick value (or the default)
  function fillLang(sel, value) {
    sel.textContent = '';
    LANGS.forEach(function (l) {
      var o = document.createElement('option');
      o.value = l;
      o.textContent = l.toUpperCase();
      sel.appendChild(o);
    });
    sel.value = LANGS.indexOf(value) >= 0 ? value : DEFAULT_LANG;
  }

  function langSelect(value) {
    var sel = document.createElement('select');
    sel.className = 'input email-editor__lang';
    sel.setAttribute('aria-label', 'Email language');
    fillLang(sel, value);
    return sel;
  }

  // The browser language when the server has it, else the server's default
  function preferredLang() {
    var l = (navigator.language || '').toLowerCase();
    return LANGS.indexOf(l) >= 0 ? l : LANGS.indexOf(l.slice(0, 2)) >= 0 ? l.slice(0, 2) : DEFAULT_LANG;
  }

  // Address list: an input with "+" above one row per address; decorate(li, address) adds per-row extras.
  // initial is [{email, lang}]; the language selects show only after showLang(true).
  // mark({address: text}) shows a red state with the reason under those rows, until unmark or the address is removed
  function createEmailEditor(initial, decorate, inputId) {
    var items = (initial || []).map(function (g) { return { email: g.email, lang: g.lang }; });
    var withLang = false;
    // {address: {text, announced}}: the reason is read out by screen readers when it first appears, not at every redraw
    var marks = {};
    var uid = 0;
    var root = document.createElement('div');
    root.className = 'email-editor';
    var addRow = document.createElement('div');
    addRow.className = 'email-editor__add';
    var input = document.createElement('input');
    input.type = 'email';
    input.className = 'input';
    input.autocomplete = 'off';
    input.placeholder = 'guest@example.com';
    input.setAttribute('inputmode', 'email');
    input.setAttribute('aria-label', 'Email address to add');
    if (inputId) input.id = inputId;
    var addLang = langSelect(preferredLang());
    var plus = document.createElement('button');
    plus.type = 'button';
    plus.className = 'btn btn--icon email-editor__btn';
    plus.innerHTML = icon('plus', 18);
    plus.title = 'Add';
    plus.setAttribute('aria-label', 'Add email address');
    var msg = document.createElement('div');
    msg.className = 'form-hint email-editor__msg';
    msg.setAttribute('role', 'alert');
    var list = document.createElement('ul');
    list.className = 'email-editor__list';
    addRow.appendChild(input);
    addRow.appendChild(addLang);
    addRow.appendChild(plus);
    root.appendChild(addRow);
    root.appendChild(msg);
    root.appendChild(list);

    function render() {
      // The last choice is kept; the languages may have arrived since the editor was built
      fillLang(addLang, addLang.value || preferredLang());
      addLang.classList.toggle('hidden', !withLang);
      list.textContent = '';
      items.forEach(function (g) {
        var li = document.createElement('li');
        li.className = 'email-editor__row';
        var addr = document.createElement('span');
        addr.className = 'email-editor__addr';
        addr.textContent = g.email;
        addr.title = g.email;
        li.appendChild(addr);
        if (decorate) decorate(li, g.email);
        if (withLang) {
          var sel = langSelect(g.lang);
          sel.onchange = function () { g.lang = sel.value; };
          li.appendChild(sel);
        }
        var rm = document.createElement('button');
        rm.type = 'button';
        rm.className = 'btn btn--icon btn--danger email-editor__btn';
        rm.innerHTML = icon('trash', 16);
        rm.title = 'Remove';
        rm.setAttribute('aria-label', 'Remove ' + g.email);
        rm.onclick = function () {
          items.splice(items.indexOf(g), 1);
          delete marks[g.email];
          msg.textContent = '';
          render();
          input.focus();
        };
        li.appendChild(rm);
        var mark = marks[g.email];
        if (mark) {
          li.classList.add('email-editor__row--rejected');
          var why = document.createElement('div');
          why.className = 'email-editor__reason';
          why.id = 'emailReason' + (uid++);
          if (!mark.announced) {
            why.setAttribute('role', 'alert');
            mark.announced = true;
          }
          why.innerHTML = icon('alert', 14) + '<span></span>';
          why.lastChild.textContent = mark.text;
          addr.setAttribute('aria-describedby', why.id);
          li.appendChild(why);
        }
        list.appendChild(li);
      });
    }

    function has(a) {
      return items.some(function (g) { return g.email === a; });
    }

    // Adds every valid new address in the selected language; the others stay in the input with a message.
    // True when all were added
    function addText(text) {
      var bad = [];
      text.split(/[\s,;]+/).forEach(function (raw) {
        var a = raw.trim().toLowerCase();
        if (!a) return;
        if (!EMAIL_RE.test(a)) bad.push({ a: a, why: 'is not a valid email address.' });
        else if (has(a)) bad.push({ a: a, why: 'is already in the list.' });
        else items.push({ email: a, lang: addLang.value });
      });
      input.value = bad.map(function (b) { return b.a; }).join(', ');
      msg.textContent = bad.map(function (b) { return b.a + ' ' + b.why; }).join(' ');
      render();
      input.focus();
      return bad.length === 0;
    }

    plus.onclick = function () { addText(input.value); };
    input.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      if (input.value.trim()) addText(input.value);
    });
    input.addEventListener('input', function () { msg.textContent = ''; });
    // An email input drops line breaks from pasted text, so take the text before it does
    input.addEventListener('paste', function (e) {
      var text = e.clipboardData ? e.clipboardData.getData('text') : '';
      if (/[\s,;]/.test(text.trim())) {
        e.preventDefault();
        addText(text);
      }
    });
    render();

    return {
      el: root,
      render: render,
      showLang: function (on) { withLang = on; render(); },
      emails: function () { return items.map(function (g) { return g.email; }); },
      // What the API takes: {email, lang} items when languages matter, plain addresses otherwise
      payload: function () {
        return items.map(function (g) { return withLang ? { email: g.email, lang: g.lang } : g.email; });
      },
      langOf: function (a) {
        var g = items.filter(function (x) { return x.email === a; })[0];
        return g ? g.lang : DEFAULT_LANG;
      },
      setMessage: function (text) { msg.textContent = text; },
      // Adds what is typed but not yet added; false (with a message) when it cannot be
      commit: function () { return input.value.trim() ? addText(input.value) : true; },
      mark: function (reasons) {
        Object.keys(reasons).forEach(function (a) { marks[a] = { text: reasons[a], announced: false }; });
        render();
      },
      unmark: function (addresses) { addresses.forEach(function (a) { delete marks[a]; }); render(); },
      reset: function () { items = []; marks = {}; input.value = ''; msg.textContent = ''; render(); },
    };
  }

  window.__emailEditor = {
    create: createEmailEditor,
    icon: icon,
    setLangs: function (langs, def) { LANGS = langs || []; DEFAULT_LANG = def || 'en'; },
  };
})();
