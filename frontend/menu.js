// Admin dashboard logic for immich-drop
// Admin-only templates escape all values via escAttr().

(function () {
  var albumSelectWrap = document.getElementById('albumSelectWrap');
  var albumSelect = document.getElementById('albumSelect');
  var albumInputWrap = document.getElementById('albumInputWrap');
  var albumInput = document.getElementById('albumInput');
  var albumHint = document.getElementById('albumHint');
  var btnCreateAlbum = document.getElementById('btnCreateAlbum');
  var btnCreate = document.getElementById('btnCreate');
  var usage = document.getElementById('usage');
  var days = document.getElementById('days');
  var result = document.getElementById('result');
  var linkOut = document.getElementById('linkOut');
  var btnCopy = document.getElementById('btnCopy');
  var qrImg = document.getElementById('qrImg');
  var passwordInput = document.getElementById('password');
  // Paths from lucide-static v1.96.0 (https://lucide.dev, ISC License, Copyright (c) 2026 Lucide Icons and Contributors)
  var ICONS = {
    plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
    trash: '<path d="M10 11v6"/><path d="M14 11v6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M3 6h18"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    send: '<path d="M10.03 15.76a3 3 0 0 0-1.8-1.8l-5.71-2.08a1 1 0 0 1 .1-1.8l17-7a1 1 0 0 1 1.3 1.3l-7 17a1 1 0 0 1-1.86-.04z"/><path d="M20.7 3.3 9.34 14.66"/>',
    resend: '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  };
  // The email languages come from the server (one template file each); set when the config arrives
  var LANGS = [];
  var DEFAULT_LANG = 'en';
  var emailsEditor = createEmailEditor([], null, 'emails');
  document.getElementById('emailsEditor').appendChild(emailsEditor.el);
  var sendEmailInput = document.getElementById('sendEmail');
  var senderInput = document.getElementById('senderName');
  // The last name used is offered again; it stays on this browser only
  try { senderInput.value = localStorage.getItem('immich_drop_sender_name') || ''; } catch (e) {}
  var ACCESS_ENABLED = false;
  var EMAIL_ENABLED = false;
  var ACCESS_ERRORS = ['access_sync_failed', 'invalid_emails', 'emails_required', 'invite_email_disabled', 'invite_no_emails', 'invite_inactive', 'invalid_sender_name'];

  function toast(text, kind) {
    if (window.__header && window.__header.showToast) {
      window.__header.showToast(text, kind || 'ok');
    }
  }

  function escAttr(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/"/g, '&quot;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  var PLATFORM_LABELS = {
    tiktok: 'TikTok',
    instagram: 'Instagram',
    reddit: 'Reddit',
    youtube: 'YouTube',
    twitter: 'X / Twitter',
    facebook: 'Facebook',
    flickr: 'Flickr',
    tumblr: 'Tumblr',
    imgur: 'Imgur',
    artstation: 'ArtStation',
    deviantart: 'DeviantArt',
    pixiv: 'Pixiv',
    danbooru: 'Danbooru',
    bluesky: 'Bluesky',
    pinterest: 'Pinterest',
  };

  function platformLabel(p) {
    var k = String(p || '').toLowerCase();
    return PLATFORM_LABELS[k] || (k ? k.charAt(0).toUpperCase() + k.slice(1) : '');
  }

  // Accessible modal helper (role="dialog", Escape key, focus restore)
  function openModal(titleText, bodyEl, small, triggerEl) {
    var dlg = document.createElement('div');
    dlg.className = 'modal-overlay';
    dlg.setAttribute('role', 'dialog');
    dlg.setAttribute('aria-modal', 'true');

    var panel = document.createElement('div');
    panel.className = 'modal-panel' + (small ? ' modal-panel--sm' : '');

    var hdr = document.createElement('div');
    hdr.className = 'modal-header';

    var titleId = 'modal-title-' + Date.now();
    var h3 = document.createElement('h3');
    h3.id = titleId;
    h3.textContent = titleText;
    dlg.setAttribute('aria-labelledby', titleId);

    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'btn btn--sm';
    closeBtn.textContent = 'Close';

    function close() {
      document.removeEventListener('keydown', onKey);
      dlg.remove();
      if (triggerEl && triggerEl.focus) {
        try { triggerEl.focus(); } catch (e) {}
      }
    }

    function onKey(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    }

    closeBtn.onclick = close;
    dlg.onclick = function (e) {
      if (e.target === dlg) close();
    };
    document.addEventListener('keydown', onKey);

    hdr.appendChild(h3);
    hdr.appendChild(closeBtn);
    panel.appendChild(hdr);
    panel.appendChild(bodyEl);
    dlg.appendChild(panel);
    document.body.appendChild(dlg);
    closeBtn.focus();
    return { close: close };
  }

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
  // initial is [{email, lang}]; the language selects show only after showLang(true)
  function createEmailEditor(initial, decorate, inputId) {
    var items = (initial || []).map(function (g) { return { email: g.email, lang: g.lang }; });
    var withLang = false;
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
    var addLang = langSelect('');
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
          msg.textContent = '';
          render();
          input.focus();
        };
        li.appendChild(rm);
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
      reset: function () { items = []; input.value = ''; msg.textContent = ''; render(); },
    };
  }

  // --- Albums & Create Link ---
  async function loadAlbums(selectId) {
    try {
      var r = await fetch('/api/albums');
      if (r.status === 403) {
        albumHint.textContent = 'Cannot list albums with this login. Enter an album name or leave blank.';
        albumInputWrap.classList.remove('hidden');
        return;
      }
      if (!r.ok) throw new Error('load');
      var list = await r.json();
      if (Array.isArray(list)) {
        var opts = [{ id: '', name: 'No album' }].concat(
          list.map(function (a) {
            return { id: a.id, name: a.albumName || a.title || a.id };
          })
        );
        albumSelect.innerHTML = opts
          .map(function (a) {
            return '<option value="' + escAttr(a.id) + '">' + escAttr(a.name) + '</option>';
          })
          .join('');
        if (selectId) albumSelect.value = selectId;
        albumSelectWrap.classList.remove('hidden');
        albumInputWrap.classList.remove('hidden');
        albumHint.textContent = 'Select an album or create a new one.';
      }
    } catch (e) {
      albumInputWrap.classList.remove('hidden');
      albumHint.textContent = 'Could not load albums. Enter an album name or leave blank.';
    }
  }

  btnCreateAlbum.onclick = async function () {
    var name = albumInput.value.trim();
    if (!name) {
      toast('Enter an album name.', 'warn');
      albumInput.focus();
      return;
    }
    btnCreateAlbum.disabled = true;
    btnCreateAlbum.textContent = 'Creating...';
    try {
      var r = await fetch('/api/albums', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ name: name }),
      });
      var j = await r.json().catch(function () { return {}; });
      if (!r.ok) {
        toast('Could not create album.', 'err');
        return;
      }
      albumInput.value = '';
      toast('Album "' + name + '" created.', 'ok');
      await loadAlbums(j && j.id ? j.id : '');
    } catch (err) {
      toast('Could not create album.', 'err');
    } finally {
      btnCreateAlbum.disabled = false;
      btnCreateAlbum.textContent = 'Create album';
    }
  };

  // The email part of the create result: all sent, some failed, or none sent
  function createdToast(j, hasPassword) {
    var failed = j.emailFailed;
    if (!failed) return toast('Invite link created.', 'ok');
    if (!failed.length) {
      return toast('Invite link created and sent by email.' + (hasPassword ? ' The password is not in the email.' : ''), 'ok');
    }
    var all = emailsEditor.emails().length;
    toast(failed.length >= all
      ? 'Invite link created, but the email could not be sent. Copy the link.'
      : 'Invite link created. Not sent to: ' + failed.join(', ') + '. Copy the link or use Edit.', 'warn');
  }

  btnCreate.onclick = async function () {
    var albumId = null;
    var albumName = null;
    if (!albumSelectWrap.classList.contains('hidden') && albumSelect.value) {
      albumId = albumSelect.value;
      var selectedOption = albumSelect.options[albumSelect.selectedIndex];
      albumName = selectedOption ? selectedOption.text : null;
    } else if (albumInput.value.trim()) {
      albumName = albumInput.value.trim();
    }
    var payload = { maxUses: parseInt(usage.value, 10) };
    var d = days.value.trim();
    if (d) payload.expiresDays = parseInt(d, 10);
    if (albumName) payload.albumName = albumName;
    if (albumId) payload.albumId = albumId;
    var pw = passwordInput && passwordInput.value ? passwordInput.value.trim() : '';
    if (pw) payload.password = pw;
    var allowUrl = document.getElementById('allowUrl');
    if (allowUrl && allowUrl.checked) payload.allowUrlUploads = true;
    if (ACCESS_ENABLED) {
      if (!emailsEditor.commit()) return;
      payload.emails = emailsEditor.payload();
      if (EMAIL_ENABLED && sendEmailInput.checked) payload.sendEmail = true;
    }
    if (EMAIL_ENABLED) {
      payload.senderName = senderInput.value.trim();
      try { localStorage.setItem('immich_drop_sender_name', payload.senderName); } catch (e) {}
    }

    btnCreate.disabled = true;
    btnCreate.textContent = 'Creating...';
    try {
      var r = await fetch('/api/invites', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload),
      });
      var j = await r.json().catch(function () { return {}; });
      if (!r.ok) {
        toast(ACCESS_ERRORS.indexOf(j.error) >= 0 ? window.__header.formatApiError(j.error) : 'Could not create invite link.', 'err');
        return;
      }
      var link = j.absoluteUrl || location.origin + j.url;
      linkOut.value = link;
      qrImg.src = '/api/qr?text=' + encodeURIComponent(link);
      result.classList.remove('hidden');
      createdToast(j, !!pw);
      if (j && j.token) LAST_CREATED_TOKEN = j.token;
      await loadInvites();
      days.value = '';
      passwordInput.value = '';
      emailsEditor.reset();
      if (allowUrl) allowUrl.checked = false;
    } catch (err) {
      toast('Could not create invite link.', 'err');
    } finally {
      btnCreate.disabled = false;
      btnCreate.textContent = 'Create link';
    }
  };

  btnCopy.onclick = async function () {
    var text = linkOut.value || '';
    if (!text) return;
    var ok = await window.__header.copyText(text);
    if (ok) {
      btnCopy.textContent = 'Copied';
      setTimeout(function () { btnCopy.textContent = 'Copy'; }, 1200);
    } else {
      toast('Copy failed. Select the link manually.', 'err');
    }
  };

  loadAlbums();

  window.__header.getConfig().then(function (cfg) {
    ACCESS_ENABLED = !!(cfg && cfg.access_invites_enabled);
    EMAIL_ENABLED = !!(cfg && cfg.invite_email_enabled);
    LANGS = (cfg && cfg.invite_email_langs) || [];
    DEFAULT_LANG = (cfg && cfg.invite_email_lang) || 'en';
    emailsEditor.showLang(EMAIL_ENABLED);
    document.getElementById('emailsRow').classList.toggle('hidden', !ACCESS_ENABLED);
    document.getElementById('sendEmailRow').classList.toggle('hidden', !EMAIL_ENABLED);
    document.getElementById('senderRow').classList.toggle('hidden', !EMAIL_ENABLED);
    document.getElementById('thEmails').classList.toggle('hidden', !ACCESS_ENABLED);
    renderInvites();
  });

  // --- Manage Links ---
  var searchQ = document.getElementById('searchQ');
  var sortSel = document.getElementById('sortSel');
  var btnRefresh = document.getElementById('btnRefresh');
  var invitesTBody = document.getElementById('invitesTBody');
  var chkAll = document.getElementById('chkAll');
  var btnDisableSel = document.getElementById('btnDisableSel');
  var btnEnableSel = document.getElementById('btnEnableSel');
  var btnDeleteSel = document.getElementById('btnDeleteSel');
  var INVITES = [];
  var LAST_CREATED_TOKEN = null;

  // Cloudflare is out of sync after a change that was saved anyway; the server retries
  function notify(j, text) {
    var behind = j && j.accessSynced === false;
    toast(behind ? 'Saved. Cloudflare Access will update shortly.' : text, behind ? 'warn' : 'ok');
  }

  function updateBulkButtons() {
    var count = invitesTBody.querySelectorAll('.chkRow:checked').length;
    var suffix = count > 0 ? ' (' + count + ')' : '';
    btnDisableSel.disabled = count === 0;
    btnEnableSel.disabled = count === 0;
    btnDeleteSel.disabled = count === 0;
    btnDisableSel.textContent = 'Disable' + suffix;
    btnEnableSel.textContent = 'Enable' + suffix;
    btnDeleteSel.textContent = 'Delete' + suffix;
  }

  async function loadInvites() {
    var params = new URLSearchParams();
    var q = (searchQ.value || '').trim();
    if (q) params.set('q', q);
    var sort = (sortSel.value || '').trim();
    if (sort) params.set('sort', sort);
    try {
      var r = await fetch('/api/invites?' + params.toString());
      var j = await r.json();
      INVITES = j && j.items ? j.items : [];
    } catch (e) {
      INVITES = [];
    }
    renderInvites();
  }

  function statusBadge(row) {
    var inactive = String(row.inactiveReason || '');
    if (/expired|claimed|exhausted/i.test(inactive)) {
      var label = inactive === 'claimed' || inactive === 'exhausted' ? 'Used' : 'Expired';
      return '<span class="badge badge--red">' + escAttr(label) + '</span>';
    }
    if (row.active) return '<span class="badge badge--green">Active</span>';
    if (/disabled/i.test(inactive)) return '<span class="badge badge--amber">Disabled</span>';
    return '<span class="badge">Inactive</span>';
  }

  function formatBytes(bytes) {
    var b = Number(bytes || 0);
    if (!b) return '0 B';
    var units = ['B', 'KB', 'MB', 'GB', 'TB'];
    var i = Math.floor(Math.log(b) / Math.log(1024));
    var value = b / Math.pow(1024, i);
    return value.toFixed(value >= 10 || i === 0 ? 0 : 1) + ' ' + units[i];
  }

  function formGroup(labelText, input, id, forId) {
    var g = document.createElement('div');
    g.className = 'form-group';
    var l = document.createElement('label');
    l.className = 'form-label';
    l.htmlFor = forId || id;
    l.textContent = labelText;
    input.id = id;
    g.appendChild(l);
    g.appendChild(input);
    return g;
  }

  function dayOf(row) {
    return row.expiresAt ? new Date(row.expiresAt).toISOString().slice(0, 10) : '';
  }

  // One modal for everything a row can change; Save sends one PATCH with the changed fields only
  function openEdit(row, token) {
    var base = { name: (row.name || '').trim(), day: dayOf(row), url: !!row.allowUrlUploads, sender: row.senderName || '' };
    var saved = {};
    // What the server holds per address: {lang, sent}
    function setSaved(guests) {
      row.guests = guests;
      saved = {};
      guests.forEach(function (g) { saved[g.email] = { lang: g.lang, sent: g.sent }; });
    }
    setSaved(row.guests || []);
    var editor = null;
    var handle;
    var body = document.createElement('div');

    var nameIn = document.createElement('input');
    nameIn.type = 'text';
    nameIn.className = 'input';
    nameIn.value = row.name || '';
    var dayIn = document.createElement('input');
    dayIn.type = 'date';
    dayIn.className = 'input';
    dayIn.value = base.day;
    var urlLabel = document.createElement('label');
    urlLabel.className = 'check-row mb-3';
    var urlIn = document.createElement('input');
    urlIn.type = 'checkbox';
    urlIn.checked = base.url;
    var urlText = document.createElement('span');
    urlText.textContent = 'Allow URL uploads';
    urlLabel.appendChild(urlIn);
    urlLabel.appendChild(urlText);
    body.appendChild(formGroup('Name', nameIn, 'editName'));
    body.appendChild(formGroup('Expires', dayIn, 'editExpires'));
    body.appendChild(urlLabel);
    var senderIn = null;
    if (EMAIL_ENABLED) {
      senderIn = document.createElement('input');
      senderIn.type = 'text';
      senderIn.maxLength = 60;
      senderIn.className = 'input';
      senderIn.value = base.sender;
      var senderGroup = formGroup('Your name (optional)', senderIn, 'editSender');
      var senderHint = document.createElement('div');
      senderHint.className = 'form-hint';
      senderHint.textContent = 'Guests see it in the email.';
      senderGroup.appendChild(senderHint);
      body.appendChild(senderGroup);
    }

    var sendNew = null;
    if (ACCESS_ENABLED) {
      var sendOne = async function (address, button) {
        button.disabled = true;
        try {
          var r = await fetch('/api/invite/' + token + '/email', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ emails: [{ email: address, lang: editor.langOf(address) }] }),
          });
          var j = await r.json().catch(function () { return {}; });
          if (!r.ok) {
            toast(ACCESS_ERRORS.indexOf(j.error) >= 0 ? window.__header.formatApiError(j.error) : 'Could not send the email.', 'err');
          } else {
            setSaved(j.guests || row.guests);
            toast(j.emailFailed.length ? 'Could not send to ' + address + '.' : 'Link sent to ' + address + '.', j.emailFailed.length ? 'err' : 'ok');
          }
        } catch (e) {
          toast('Could not send the email.', 'err');
        }
        editor.render();
        renderInvites();
      };
      // Only saved addresses can be sent to; the state comes from the server
      var decorate = !EMAIL_ENABLED ? null : function (li, address) {
        if (!saved[address]) return;
        var isSent = saved[address].sent;
        var badge = document.createElement('span');
        badge.className = 'email-editor__state badge ' + (isSent ? 'badge--green' : 'badge--amber');
        badge.innerHTML = icon(isSent ? 'check' : 'clock', 12) + (isSent ? 'Sent' : 'Not sent');
        var send = document.createElement('button');
        send.type = 'button';
        send.className = 'btn btn--sm email-editor__send';
        send.innerHTML = icon(isSent ? 'resend' : 'send', 14) + (isSent ? 'Send again' : 'Send');
        send.setAttribute('aria-label', send.textContent + ' to ' + address);
        send.onclick = function () { sendOne(address, send); };
        li.appendChild(badge);
        li.appendChild(send);
      };
      editor = createEmailEditor(row.guests, decorate, 'editEmails');
      editor.showLang(EMAIL_ENABLED);
      body.appendChild(formGroup('Allowed emails', editor.el, 'editEmailsGroup', 'editEmails'));
      if (EMAIL_ENABLED) {
        sendNew = document.createElement('input');
        sendNew.type = 'checkbox';
        sendNew.checked = true;
        var sendLabel = document.createElement('label');
        sendLabel.className = 'check-row';
        var sendText = document.createElement('span');
        sendText.textContent = 'Send the link to new addresses';
        sendLabel.appendChild(sendNew);
        sendLabel.appendChild(sendText);
        body.appendChild(sendLabel);
      }
    }

    var cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn';
    cancel.textContent = 'Cancel';
    cancel.onclick = function () { handle.close(); };
    var save = document.createElement('button');
    save.type = 'button';
    save.className = 'btn btn--primary';
    save.textContent = 'Save';
    var footer = document.createElement('div');
    footer.className = 'form-actions form-actions--end mt-3';
    footer.appendChild(cancel);
    footer.appendChild(save);
    body.appendChild(footer);

    save.onclick = async function () {
      if (editor && !editor.commit()) return;
      var payload = {};
      var name = nameIn.value.trim();
      if (name !== base.name) payload.name = name;
      // The date means the end of that day, as it always did; untouched, the stored time stays
      if (dayIn.value !== base.day) {
        if (dayIn.value) {
          var dt = new Date(dayIn.value);
          dt.setHours(23, 59, 59, 999);
          payload.expiresAt = dt.toISOString().slice(0, 19);
        } else {
          payload.expiresAt = null;
        }
      }
      if (urlIn.checked !== base.url) payload.allowUrlUploads = urlIn.checked;
      if (senderIn && senderIn.value.trim() !== base.sender) payload.senderName = senderIn.value.trim();
      var emails = editor ? editor.emails() : [];
      if (editor && !emails.length) {
        editor.setMessage('Keep at least one address.');
        return;
      }
      var before = Object.keys(saved);
      var added = emails.filter(function (a) { return !saved[a]; });
      var langChanged = emails.some(function (a) { return saved[a] && saved[a].lang !== editor.langOf(a); });
      if (editor && (added.length || emails.length !== before.length || langChanged)) payload.emails = editor.payload();
      if (!Object.keys(payload).length) {
        handle.close();
        return;
      }
      save.disabled = true;
      try {
        var r = await fetch('/api/invite/' + token, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify(payload),
        });
        var j = await r.json().catch(function () { return {}; });
        if (!r.ok) {
          toast(ACCESS_ERRORS.indexOf(j.error) >= 0 ? window.__header.formatApiError(j.error) : 'Could not update link.', 'err');
          return;
        }
        notify(j, 'Link updated.');
        base = { name: name, day: dayIn.value, url: urlIn.checked, sender: senderIn ? senderIn.value.trim() : base.sender };
        row.senderName = base.sender;
        if (payload.emails) {
          setSaved(emails.map(function (a) {
            return { email: a, lang: editor.langOf(a), sent: !!(saved[a] && saved[a].sent) };
          }));
        }
        var failed = [];
        if (sendNew && sendNew.checked && added.length) {
          var rs = await fetch('/api/invite/' + token + '/email', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ emails: added }),
          });
          var js = await rs.json().catch(function () { return {}; });
          failed = rs.ok ? js.emailFailed : added;
          if (rs.ok) setSaved(js.guests || row.guests);
        }
        await loadInvites();
        if (failed.length) {
          editor.render();
          toast('Saved. Not sent to: ' + failed.join(', ') + '. Use Send to try again.', 'warn');
          return;
        }
        handle.close();
      } catch (e) {
        toast('Could not update link.', 'err');
      } finally {
        save.disabled = false;
      }
    };

    // The list is redrawn under the modal, so focus goes back to the new Edit button
    var trigger = { focus: function () {
      var b = invitesTBody.querySelector('.btnEdit[data-token="' + token + '"]');
      if (b) b.focus();
    } };
    handle = openModal('Edit link', body, false, trigger);
  }

  function renderInvites() {
    if (!INVITES.length) {
      var emptyMsg = (searchQ.value || '').trim() ? 'No matching links.' : 'No invite links yet.';
      invitesTBody.innerHTML = '<tr><td colspan="' + (ACCESS_ENABLED ? 9 : 8) + '" class="table-empty">' + escAttr(emptyMsg) + '</td></tr>';
      if (chkAll) chkAll.checked = false;
      updateBulkButtons();
      return;
    }

    var rows = '';
    for (var i = 0; i < INVITES.length; i++) {
      var row = INVITES[i];
      var status = statusBadge(row);
      var uses = row.maxUses < 0 ? String(row.used || 0) + ' / Unlimited' : (row.used || 0) + ' / ' + row.maxUses;
      var url = row.absoluteUrl;
      var nameEsc = escAttr(row.name);
      var expVal = dayOf(row);
      var emails = (row.guests || []).map(function (g) { return g.email; });
      var unsent = (row.guests || []).filter(function (g) { return !g.sent; }).length;
      var expTitle = row.expiresAt ? new Date(row.expiresAt).toLocaleString() : 'Never expires';
      rows +=
        '<tr data-token="' + escAttr(row.token) + '">'
        + '<td class="td-checkbox"><input class="chkRow" type="checkbox" data-token="' + escAttr(row.token) + '" aria-label="Select ' + nameEsc + '"/></td>'
        + '<td class="td-name" data-label="Name" title="' + nameEsc + '">' + nameEsc + '</td>'
        + '<td data-label="Status">' + status + '</td>'
        + '<td data-label="Uses" style="white-space:nowrap;">' + escAttr(uses) + '</td>'
        + '<td data-label="Expires" title="' + escAttr(expTitle) + '">' + escAttr(expVal || 'Never') + '</td>'
        + '<td data-label="Album">' + escAttr(row.albumName || 'None') + '</td>'
        + (ACCESS_ENABLED ? '<td class="td-name" data-label="Emails" title="' + escAttr(emails.join(', ')) + '">' + escAttr(emails.length === 1 ? emails[0] : emails.length + ' addresses')
          + (EMAIL_ENABLED && unsent ? ' <span class="badge badge--amber">' + unsent + ' not sent</span>' : '') + '</td>' : '')
        + '<td data-label="URLs">' + (row.allowUrlUploads ? '<span class="badge badge--green">Yes</span>' : '<span class="badge">No</span>') + '</td>'
        + '<td class="td-actions">'
        + '<div class="row-actions">'
        + '<button type="button" class="btnDetails btn btn--sm btn--icon has-tooltip" data-token="' + escAttr(row.token) + '" aria-label="Uploads"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="16" height="16" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 16v-4"/><path d="M12 8h.01"/></svg><span class="btn-label">Uploads</span><span class="tooltip">Uploads</span></button>'
        + '<button type="button" class="btnQR btn btn--sm btn--icon has-tooltip" data-url="' + escAttr(url) + '" aria-label="QR code"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" width="16" height="16" aria-hidden="true"><path d="M3 3h8v8H3V3zm2 2v4h4V5H5zm8-2h8v8h-8V3zm2 2v4h4V5h-4zM3 13h8v8H3v-8zm2 2v4h4v-4H5zm12 0h-2v2h2v2h-4v2h6v-6h-2v0zm-4-2h2v2h-2v-2zm6-2h2v2h-2v-2z"/></svg><span class="btn-label">QR</span><span class="tooltip">QR code</span></button>'
        + '<a class="btn btn--sm btn--icon has-tooltip" target="_blank" rel="noopener" href="' + escAttr(url) + '" aria-label="Open link"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" width="16" height="16" aria-hidden="true"><path d="M14 3h7v7h-2V6.414l-9.293 9.293-1.414-1.414L17.586 5H14V3z"/><path d="M5 5h6v2H7v10h10v-4h2v6H5V5z"/></svg><span class="btn-label">Open</span><span class="tooltip">Open</span></a>'
        + '<button type="button" class="btnCopyLink btn btn--sm btn--icon has-tooltip" data-url="' + escAttr(url) + '" aria-label="Copy link"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" width="16" height="16" aria-hidden="true"><path d="M16 1H4a2 2 0 0 0-2 2v12h2V3h12V1zm3 4H8a2 2 0 0 0-2 2v14h13a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11v14z"/></svg><span class="btn-label">Copy</span><span class="tooltip">Copy</span></button>'
        + '<button type="button" class="btnEdit btn btn--sm btn--icon has-tooltip" data-token="' + escAttr(row.token) + '" aria-label="Edit"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" width="16" height="16" aria-hidden="true"><path d="M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04a1 1 0 0 0 0-1.41l-2.34-2.34a1 1 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z"/></svg><span class="btn-label">Edit</span><span class="tooltip">Edit</span></button>'
        + '</div></td></tr>';
    }
    invitesTBody.innerHTML = rows;

    invitesTBody.querySelectorAll('.chkRow').forEach(function (chk) {
      chk.addEventListener('change', function () {
        var all = invitesTBody.querySelectorAll('.chkRow');
        var checked = invitesTBody.querySelectorAll('.chkRow:checked');
        if (chkAll) chkAll.checked = all.length > 0 && checked.length === all.length;
        updateBulkButtons();
      });
    });

    invitesTBody.querySelectorAll('.btnEdit').forEach(function (btn) {
      btn.onclick = function () {
        var token = btn.getAttribute('data-token');
        var row = INVITES.filter(function (r) { return r.token === token; })[0];
        if (row) openEdit(row, token);
      };
    });

    invitesTBody.querySelectorAll('.btnDetails').forEach(function (btn) {
      btn.onclick = async function () {
        var token = btn.getAttribute('data-token');
        try {
          var r = await fetch('/api/invite/' + token + '/uploads');
          if (!r.ok) throw new Error('fetch');
          var j = await r.json();
          var items = j && j.items ? j.items : [];
          var body = document.createElement('div');
          body.className = 'modal-body-scroll';
          var hasEmail = items.some(function (it) { return it.accessEmail; });
          if (items.length) {
            var tbl =
              '<table class="data-table data-table--responsive"><thead><tr><th>When</th><th>IP</th>' + (hasEmail ? '<th>Email</th>' : '') + '<th>Filename</th><th>Size</th></tr></thead><tbody>';
            items.forEach(function (it) {
              tbl +=
                '<tr>'
                + '<td data-label="When">' + escAttr(new Date(it.uploadedAt).toLocaleString()) + '</td>'
                + '<td data-label="IP" class="text-mono text-xs">' + escAttr(it.ip || '-') + '</td>'
                + (hasEmail ? '<td data-label="Email" style="overflow-wrap:anywhere;">' + escAttr(it.accessEmail || '-') + '</td>' : '')
                + '<td data-label="File" style="overflow-wrap:anywhere;">' + escAttr(it.filename) + '</td>'
                + '<td data-label="Size" style="white-space:nowrap;">' + escAttr(formatBytes(it.size || 0)) + '</td>'
                + '</tr>';
            });
            tbl += '</tbody></table>';
            body.innerHTML = tbl;
          } else {
            body.className = 'text-sm text-secondary';
            body.textContent = 'No uploads yet.';
          }
          openModal('Uploads', body, false, btn);
        } catch (e) {
          toast('Could not load upload log.', 'err');
        }
      };
    });

    invitesTBody.querySelectorAll('.btnQR').forEach(function (btn) {
      btn.onclick = function () {
        var url = btn.getAttribute('data-url');
        var body = document.createElement('div');
        body.className = 'qr-modal-body';
        var frame = document.createElement('div');
        frame.className = 'qr-frame';
        var img = document.createElement('img');
        img.src = '/api/qr?text=' + encodeURIComponent(url);
        img.alt = 'Invite QR code';
        frame.appendChild(img);
        var linkEl = document.createElement('div');
        linkEl.className = 'qr-modal-url';
        linkEl.textContent = url;
        body.appendChild(frame);
        body.appendChild(linkEl);
        openModal('QR code', body, true, btn);
      };
    });

    invitesTBody.querySelectorAll('.btnCopyLink').forEach(function (btn) {
      btn.onclick = async function () {
        var url = btn.getAttribute('data-url');
        var origHTML = btn.innerHTML;
        var ok = await window.__header.copyText(url);
        if (ok) {
          btn.innerHTML =
            '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41L9 16.17z"/></svg><span class="btn-label">Copied</span>';
          setTimeout(function () { btn.innerHTML = origHTML; }, 1100);
        } else {
          toast('Copy failed.', 'err');
        }
      };
    });

    if (chkAll) chkAll.checked = false;
    updateBulkButtons();

    if (LAST_CREATED_TOKEN) {
      var tr = invitesTBody.querySelector('tr[data-token="' + LAST_CREATED_TOKEN + '"]');
      if (tr) {
        tr.classList.add('row-highlight');
        try { tr.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (e2) {}
        setTimeout(function () { tr.classList.remove('row-highlight'); }, 1600);
      }
      LAST_CREATED_TOKEN = null;
    }
  }

  btnRefresh.onclick = loadInvites;
  searchQ.oninput = function () {
    clearTimeout(searchQ._t);
    searchQ._t = setTimeout(loadInvites, 250);
  };
  sortSel.onchange = loadInvites;
  chkAll.onchange = function () {
    invitesTBody.querySelectorAll('.chkRow').forEach(function (c) {
      c.checked = chkAll.checked;
    });
    updateBulkButtons();
  };

  function selectedTokens() {
    return Array.from(invitesTBody.querySelectorAll('.chkRow:checked')).map(function (x) {
      return x.getAttribute('data-token');
    });
  }

  btnDisableSel.onclick = async function () {
    var toks = selectedTokens();
    if (!toks.length) return;
    try {
      var r = await fetch('/api/invites/bulk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ tokens: toks, action: 'disable' }),
      });
      if (!r.ok) throw new Error('disable');
      notify(await r.json().catch(function () { return {}; }), 'Disabled ' + toks.length + (toks.length === 1 ? ' link.' : ' links.'));
      await loadInvites();
    } catch (e) {
      toast('Could not disable selected links.', 'err');
    }
  };

  btnEnableSel.onclick = async function () {
    var toks = selectedTokens();
    if (!toks.length) return;
    try {
      var r = await fetch('/api/invites/bulk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ tokens: toks, action: 'enable' }),
      });
      if (!r.ok) throw new Error('enable');
      notify(await r.json().catch(function () { return {}; }), 'Enabled ' + toks.length + (toks.length === 1 ? ' link.' : ' links.'));
      await loadInvites();
    } catch (e) {
      toast('Could not enable selected links.', 'err');
    }
  };

  btnDeleteSel.onclick = async function () {
    var toks = selectedTokens();
    if (!toks.length) return;
    var label = toks.length === 1 ? '1 selected link' : toks.length + ' selected links';
    if (!confirm('Delete ' + label + '? This cannot be undone.')) return;
    try {
      var r = await fetch('/api/invites/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ tokens: toks }),
      });
      if (!r.ok) throw new Error('delete');
      notify(await r.json().catch(function () { return {}; }), 'Deleted ' + label + '.');
      await loadInvites();
    } catch (e) {
      toast('Could not delete selected links.', 'err');
    }
  };

  loadInvites();

  // --- Platform Cookies ---
  var cookiePlatform = document.getElementById('cookiePlatform');
  var cookieString = document.getElementById('cookieString');
  var btnSaveCookie = document.getElementById('btnSaveCookie');
  var btnRefreshCookies = document.getElementById('btnRefreshCookies');
  var cookiesTBody = document.getElementById('cookiesTBody');
  var COOKIES = [];
  var PLATFORMS = [];

  async function loadCookies() {
    try {
      var r = await fetch('/api/cookies');
      var j = await r.json();
      COOKIES = j && j.items ? j.items : [];
      PLATFORMS = j && j.platforms ? j.platforms : [];
      cookiePlatform.innerHTML =
        '<option value="">Select...</option>' +
        PLATFORMS.map(function (p) {
          return '<option value="' + escAttr(p) + '">' + escAttr(platformLabel(p)) + '</option>';
        }).join('');
    } catch (e) {
      COOKIES = [];
      PLATFORMS = [];
    }
    renderCookies();
  }

  function fmtDate(iso) {
    try {
      var d = new Date(iso);
      return d.toLocaleDateString(undefined, { day: '2-digit', month: 'short', year: '2-digit' });
    } catch (e) {
      return '-';
    }
  }

  function renderCookies() {
    if (COOKIES.length === 0) {
      cookiesTBody.innerHTML = '<tr><td colspan="4" class="table-empty">No cookies configured.</td></tr>';
      return;
    }
    var rows = '';
    for (var i = 0; i < COOKIES.length; i++) {
      var c = COOKIES[i];
      var preview = c.cookie_preview || (c.cookie_string ? c.cookie_string.slice(0, 40) + '...' : '');
      var staleBadge = c.is_stale
        ? ' <span class="badge badge--amber" title="Older than 7 days">Stale</span>'
        : '';
      var label = platformLabel(c.platform);
      rows +=
        '<tr data-platform="' + escAttr(c.platform) + '">'
        + '<td data-label="Platform" style="font-weight:500;">' + escAttr(label) + '</td>'
        + '<td data-label="Preview" class="text-mono text-xs text-secondary" style="overflow-wrap:anywhere;">' + escAttr(preview) + '</td>'
        + '<td data-label="Updated" style="white-space:nowrap;">' + escAttr(fmtDate(c.updated_at)) + staleBadge + '</td>'
        + '<td class="td-actions">'
        + '<div class="row-actions">'
        + '<button type="button" class="btnEditCookie btn btn--sm btn--icon has-tooltip" data-platform="' + escAttr(c.platform) + '" data-cookie="' + escAttr(c.cookie_string) + '" aria-label="Edit ' + escAttr(label) + '"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" width="16" height="16" aria-hidden="true"><path d="M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04c.39-.39.39-1.02 0-1.41l-2.34-2.34c-.39-.39-1.02-.39-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z"/></svg><span class="btn-label">Edit</span><span class="tooltip">Edit</span></button>'
        + '<button type="button" class="btnDeleteCookie btn btn--sm btn--icon btn--danger has-tooltip" data-platform="' + escAttr(c.platform) + '" aria-label="Delete ' + escAttr(label) + '"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" width="16" height="16" aria-hidden="true"><path d="M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"/></svg><span class="btn-label">Delete</span><span class="tooltip">Delete</span></button>'
        + '</div></td></tr>';
    }
    cookiesTBody.innerHTML = rows;

    cookiesTBody.querySelectorAll('.btnEditCookie').forEach(function (btn) {
      btn.onclick = function () {
        cookiePlatform.value = btn.getAttribute('data-platform');
        cookieString.value = btn.getAttribute('data-cookie');
        cookieString.focus();
      };
    });

    cookiesTBody.querySelectorAll('.btnDeleteCookie').forEach(function (btn) {
      btn.onclick = async function () {
        var platform = btn.getAttribute('data-platform');
        var label = platformLabel(platform);
        if (!confirm('Delete ' + label + ' cookies?')) return;
        try {
          var r = await fetch('/api/cookies/' + platform, { method: 'DELETE' });
          if (!r.ok) throw new Error('Delete failed');
          toast('Deleted ' + label + ' cookies.', 'ok');
          await loadCookies();
        } catch (e) {
          toast('Could not delete cookies.', 'err');
        }
      };
    });
  }

  btnSaveCookie.onclick = async function () {
    var platform = cookiePlatform.value.trim();
    var cookie = cookieString.value.trim();
    if (!platform) { toast('Select a platform.', 'warn'); return; }
    if (!cookie) { toast('Paste a cookie header.', 'warn'); return; }
    btnSaveCookie.disabled = true;
    btnSaveCookie.textContent = 'Saving...';
    try {
      var r = await fetch('/api/cookies', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ platform: platform, cookie_string: cookie }),
      });
      var j = await r.json().catch(function () { return {}; });
      if (!r.ok) {
        toast(j.error || 'Could not save cookies.', 'err');
        return;
      }
      toast('Saved ' + platformLabel(platform) + ' cookies.', 'ok');
      cookiePlatform.value = '';
      cookieString.value = '';
      await loadCookies();
    } catch (e) {
      toast('Could not save cookies.', 'err');
    } finally {
      btnSaveCookie.disabled = false;
      btnSaveCookie.textContent = 'Save cookie';
    }
  };

  btnRefreshCookies.onclick = loadCookies;
  loadCookies();

  // --- Reddit API credentials ---
  var redditClientId = document.getElementById('redditClientId');
  var redditRefreshToken = document.getElementById('redditRefreshToken');
  var redditUserAgent = document.getElementById('redditUserAgent');
  var btnSaveReddit = document.getElementById('btnSaveReddit');
  var btnClearReddit = document.getElementById('btnClearReddit');
  var redditStatus = document.getElementById('redditStatus');

  function renderRedditSettings(j) {
    if (redditClientId) redditClientId.value = j.client_id || '';
    if (redditUserAgent) redditUserAgent.value = j.user_agent || '';
    if (redditRefreshToken) redditRefreshToken.value = '';
    if (!redditStatus) return;
    var label = { menu: 'Saved in menu', env: 'From environment' }[j.source] || 'Not configured';
    if (j.source !== 'none') {
      label += j.has_refresh_token ? ' (refresh token set)' : ' (no refresh token)';
    }
    redditStatus.textContent = label;
  }

  async function loadRedditSettings() {
    if (!redditStatus) return;
    try {
      var r = await fetch('/api/settings/reddit');
      if (!r.ok) throw new Error('load');
      renderRedditSettings(await r.json());
    } catch (e) {
      redditStatus.textContent = 'Could not load Reddit settings.';
    }
  }

  if (btnSaveReddit) {
    btnSaveReddit.onclick = async function () {
      var clientId = redditClientId.value.trim();
      if (!clientId) { toast('Enter a client ID.', 'warn'); return; }
      btnSaveReddit.disabled = true;
      btnSaveReddit.textContent = 'Saving...';
      try {
        var r = await fetch('/api/settings/reddit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({
            client_id: clientId,
            refresh_token: redditRefreshToken.value.trim(),
            user_agent: redditUserAgent.value.trim(),
          }),
        });
        var j = await r.json().catch(function () { return {}; });
        if (!r.ok) {
          toast(j.error || 'Could not save Reddit credentials.', 'err');
          return;
        }
        toast('Saved Reddit credentials.', 'ok');
        renderRedditSettings(j);
      } catch (e) {
        toast('Could not save Reddit credentials.', 'err');
      } finally {
        btnSaveReddit.disabled = false;
        btnSaveReddit.textContent = 'Save';
      }
    };
  }

  if (btnClearReddit) {
    btnClearReddit.onclick = async function () {
      if (!confirm('Clear saved Reddit credentials?')) return;
      btnClearReddit.disabled = true;
      try {
        var r = await fetch('/api/settings/reddit', { method: 'DELETE' });
        if (!r.ok) throw new Error('clear');
        toast('Cleared Reddit credentials.', 'ok');
        renderRedditSettings(await r.json());
      } catch (e) {
        toast('Could not clear Reddit credentials.', 'err');
      } finally {
        btnClearReddit.disabled = false;
      }
    };
  }

  loadRedditSettings();
})();
