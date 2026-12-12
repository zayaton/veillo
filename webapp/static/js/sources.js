// Sources page, sections 02-04: connector switches, social media accounts, uploaded files.
// (Section 01, the websites, is urls.js.)
(function () {
  var cfg = window.URLS_CFG;
  var manual = (cfg.accounts || []).slice();         // accounts typed by the expert
  var hidden = {};                                   // accounts the expert removed (platform|handle)
  var uploads = (cfg.uploads || []).slice();

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'})[c]; }); }
  function key(a) { return a.platform + '|' + String(a.handle || '').toLowerCase(); }
  function $(id) { return document.getElementById(id); }

  // ------------------------------------------------------------ 02 connector switches
  var toggles = Array.prototype.slice.call(document.querySelectorAll('.src-toggle'));
  function countSources() {
    var n = 0;
    toggles.forEach(function (t) { t.closest('.src-card').classList.toggle('on', t.checked); if (t.checked) n++; });
    $('s-src').textContent = n;
    estimate();
  }
  toggles.forEach(function (t) { t.addEventListener('change', countSources); });

  function estimate() {
    var sites = +$('s-sites').textContent || 0, src = +$('s-src').textContent || 0;
    var minutes = Math.max(3, Math.round(2 + sites * 0.6 + src * 0.5));
    $('s-time').textContent = '≈ ' + minutes + ' min';
  }

  // ------------------------------------------------------------ 03 social accounts
  function fromWebsites() {
    var out = [];
    (window.URLS_STATE ? window.URLS_STATE.rows() : []).forEach(function (r) {
      if (!r.selected) return;
      (r.socials || []).forEach(function (a) {
        out.push({ platform: a.platform, handle: a.handle, url: a.url, owner: a.owner || r.owner, from: r.url.replace(/^https?:\/\//, '').split('/')[0] });
      });
    });
    (cfg.discovered || []).forEach(function (a) { out.push(Object.assign({ from: 'last collection' }, a)); });
    return out;
  }
  function allAccounts() {
    var seen = {}, list = [];
    manual.map(function (a) { return Object.assign({ from: 'added by you', manual: true }, a); })
      .concat(fromWebsites()).forEach(function (a) {
        var k = key(a);
        if (seen[k] || hidden[k]) return;
        seen[k] = 1;
        list.push(a);
      });
    return list;
  }
  function renderAccounts() {
    var list = allAccounts(), box = $('acc-list');
    var readable = list.filter(function (a) { return cfg.readable.indexOf(a.platform) > -1; });
    $('s-acc').textContent = readable.length;
    if (!list.length) {
      box.innerHTML = '<div class="empty"><b>No account yet</b>Accounts appear here when a website links to them (usually in its footer), or add one below.</div>';
      return;
    }
    var closed = list.filter(function (a) { return cfg.readable.indexOf(a.platform) < 0; });
    var html = readable.map(function (a) {
      var ro = cfg.readable.indexOf(a.platform) < 0;
      var owners = '<option value="">—</option>' + cfg.entities.map(function (e) {
        return '<option' + (a.owner === e ? ' selected' : '') + '>' + esc(e) + '</option>'; }).join('');
      return '<div class="acc' + (ro ? ' ro' : '') + '" data-k="' + esc(key(a)) + '">' +
        '<span class="plat ' + esc(a.platform) + '">' + esc(cfg.labels[a.platform] || a.platform) + '</span>' +
        '<span><a href="' + esc(a.url) + '" target="_blank" rel="noopener">' + esc(a.handle) + '</a>' +
        '<span class="from"> · ' + esc(ro ? 'found, but its API is closed or paid' : a.from) + '</span></span>' +
        (ro ? '<span></span>' : '<select class="acc-owner">' + owners + '</select>') +
        '<button type="button" class="icon-btn acc-rm" title="Remove">×</button></div>';
    }).join('');
    if (!readable.length) html = '<div class="empty"><b>No readable account</b>Add a YouTube or Telegram channel below.</div>';
    if (closed.length) {   // listed once, compactly: we found them but their APIs are closed or paid
      html += '<div class="acc-closed"><span class="kicker">Also found, not readable (closed or paid API)</span><div class="chips">' +
        closed.map(function (a) { return '<a class="chip" href="' + esc(a.url) + '" target="_blank" rel="noopener"><b>' +
          esc(cfg.labels[a.platform] || a.platform) + '</b> ' + esc(a.handle) + '</a>'; }).join('') + '</div></div>';
    }
    box.innerHTML = html;
  }
  $('acc-list').addEventListener('click', function (e) {
    var b = e.target.closest('.acc-rm');
    if (!b) return;
    var k = b.closest('.acc').dataset.k;
    manual = manual.filter(function (a) { return key(a) !== k; });
    hidden[k] = 1;
    renderAccounts();
  });
  $('acc-list').addEventListener('change', function (e) {
    if (!e.target.classList.contains('acc-owner')) return;
    var k = e.target.closest('.acc').dataset.k;
    var a = allAccounts().filter(function (x) { return key(x) === k; })[0];
    if (!a) return;
    manual = manual.filter(function (x) { return key(x) !== k; });
    manual.push({ platform: a.platform, handle: a.handle, url: a.url, owner: e.target.value || null });
    renderAccounts();
  });
  $('acc-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var platform = $('acc-platform').value, raw = $('acc-handle').value.trim();
    if (!raw) return;
    var handle = raw.replace(/^https?:\/\/(www\.)?(youtube\.com|t\.me|telegram\.me)\/(s\/)?/i, '').replace(/\/$/, '');
    if (platform === 'youtube' && !/^(@|channel\/|c\/|user\/)/.test(handle)) handle = '@' + handle;
    if (platform === 'telegram') handle = handle.replace(/^@/, '');
    var url = platform === 'youtube' ? 'https://www.youtube.com/' + handle : 'https://t.me/' + handle;
    var a = { platform: platform, handle: handle, url: url, owner: $('acc-owner').value || null };
    delete hidden[key(a)];
    manual = manual.filter(function (x) { return key(x) !== key(a); });
    manual.push(a);
    $('acc-handle').value = '';
    renderAccounts();
  });
  document.addEventListener('urls:changed', function () { renderAccounts(); estimate(); });
  document.addEventListener('urls:submit', function () {
    // removed website accounts are dropped by sending the visible list as the expert's own list
    $('accounts_json').value = JSON.stringify(allAccounts().filter(function (a) { return cfg.readable.indexOf(a.platform) > -1; })
      .map(function (a) { return { platform: a.platform, handle: a.handle, url: a.url, owner: a.owner || null }; }));
  });

  // ------------------------------------------------------------ 04 files
  function size(b) { return b > 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB'; }
  function renderFiles() {
    $('files').innerHTML = uploads.map(function (f, i) {
      return '<div class="file' + (f.busy ? ' busy' : '') + '"><span class="ext">' + esc(f.format || '…') + '</span>' +
        '<span><span class="nm">' + esc(f.name) + '</span><span class="sm">' + esc(f.busy ? 'sending to HDFS…' : (f.error || f.summary || '')) + '</span></span>' +
        '<span class="small muted num">' + (f.size ? size(f.size) : '') + '</span>' +
        (f.busy ? '<span class="spin-sm"></span>' : '<button type="button" class="icon-btn f-rm" data-i="' + i + '" title="Remove">×</button>') + '</div>';
    }).join('');
    $('s-files').textContent = uploads.filter(function (f) { return f.hdfs_path; }).length;
  }
  function send(file) {
    var item = { name: file.name, busy: true, format: file.name.split('.').pop().toLowerCase() };
    uploads.push(item);
    renderFiles();
    var fd = new FormData();
    fd.append('file', file);
    fetch(cfg.upload, { method: 'POST', body: fd, headers: { 'X-CSRFToken': window.CSRF } })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        item.busy = false;
        if (res.ok) Object.assign(item, res.file); else { item.error = res.error || 'Upload failed'; }
        renderFiles();
      })
      .catch(function () { item.busy = false; item.error = 'Upload failed (file too large?)'; renderFiles(); });
  }
  var drop = $('drop'), input = $('file-input');
  input.addEventListener('change', function () { Array.prototype.forEach.call(input.files, send); input.value = ''; });
  ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('over'); }); });
  ['dragleave', 'drop'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('over'); }); });
  drop.addEventListener('drop', function (e) { Array.prototype.forEach.call(e.dataTransfer.files, send); });
  $('files').addEventListener('click', function (e) {
    var b = e.target.closest('.f-rm');
    if (!b) return;
    var f = uploads[+b.dataset.i];
    uploads.splice(+b.dataset.i, 1);
    renderFiles();
    if (f.hdfs_path) {
      fetch(cfg.uploadDelete, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.CSRF },
        body: JSON.stringify({ hdfs_path: f.hdfs_path }) });
    }
  });

  countSources();
  renderAccounts();
  renderFiles();
})();
