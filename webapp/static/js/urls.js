// URL page: suggestions from Wikipedia, URLs added by the expert, badges loaded asynchronously.
(function () {
  var cfg = window.URLS_CFG;
  var rows = [];                 // {url, owner, selected, kind, badges, feeds, source, why, checking}
  var tbody = document.querySelector('#url-table tbody');
  // shared with sources.js (social accounts found on the websites, launch summary)
  window.URLS_STATE = { rows: function () { return rows; } };
  function changed() { document.dispatchEvent(new CustomEvent('urls:changed')); }

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'})[c]; }); }

  function post(url, body) {
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.CSRF },
      body: JSON.stringify(body) }).then(function (r) { return r.json(); });
  }

  function ownerSelect(r, i) {
    var opts = '<option value="">—</option>' + cfg.entities.map(function (e) {
      return '<option value="' + esc(e) + '"' + (r.owner === e ? ' selected' : '') + '>' + esc(e) + (e === cfg.company ? ' (you)' : '') + '</option>';
    }).join('');
    return '<select data-i="' + i + '" class="owner-sel">' + opts + '</select>';
  }

  function badgeHtml(r) {
    if (r.checking) return '<span class="muted small">checking<span class="loading-dots"></span></span>';
    if (!r.badges || !r.badges.length) return '<span class="muted small">not checked</span>';
    // labels saved by older checks, in plain words
    var OLD = { 'robots.txt OK': 'Readable', 'RSS feed': 'News feed', 'Blocked by robots.txt': 'Asks not to be read by tools',
                'Unreachable': "Can't be reached", 'Little text (JS site?)': 'Read with a browser', 'Anti-bot protection': 'Blocks automated reading' };
    return '<div class="badges">' + r.badges.filter(function (b) { return b.label !== 'Sitemap'; }).map(function (b) {
      return '<span class="pill ' + esc(b.k) + '">' + esc(OLD[b.label] || b.label) + '</span>';
    }).join('') + '</div>';
  }

  function render() {
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6"><div class="empty"><b>No URL yet</b>Add the websites you want to analyse above.</div></td></tr>';
    } else {
      tbody.innerHTML = rows.map(function (r, i) {
        return '<tr class="url-row' + (r.selected ? '' : ' unsel') + '">' +
          '<td><input type="checkbox" data-i="' + i + '" class="sel"' + (r.selected ? ' checked' : '') + '></td>' +
          '<td class="u"><a href="' + esc(r.url) + '" target="_blank" rel="noopener" title="' + esc(r.url) + '">' + esc(r.url.replace(/^https?:\/\//, '')) + '</a>' +
          '<span class="why">' + esc(r.why || (r.source === 'expert' ? 'Added by you' : '')) + '</span></td>' +
          '<td>' + ownerSelect(r, i) + '</td>' +
          '<td class="small nowrap">' + esc(r.kind || '–') + '</td>' +
          '<td>' + badgeHtml(r) + '</td>' +
          '<td><button class="icon-btn rm" data-i="' + i + '" title="Remove">×</button></td></tr>';
      }).join('');
    }
    var n = rows.filter(function (r) { return r.selected; }).length;
    document.getElementById('s-sites').textContent = n;
    document.getElementById('count-line').textContent = rows.length + ' URLs · ' + n + ' selected';
    document.getElementById('launch-btn').disabled = n === 0;
    changed();
  }

  function check(r) {
    r.checking = true;
    render();
    post(cfg.check, { url: r.url }).then(function (res) {
      r.checking = false;
      r.badges = res.badges || [];
      r.kind = res.kind || r.kind;
      r.feeds = res.feeds || [];
      r.socials = res.socials || [];
      if (res.url) {
        // two URLs that redirect to the same page: keep one row
        var twin = rows.filter(function (x) { return x !== r && x.url === res.url; })[0];
        if (twin) { rows.splice(rows.indexOf(r), 1); render(); return; }
        r.url = res.url;
      }
      if (res.kind === 'blocked' || res.ok === false) r.selected = false;
      render();
    }).catch(function () { r.checking = false; r.badges = [{ k: 'bad', label: 'Check failed' }]; render(); });
  }

  // queue the checks: 3 at a time, so we don't hammer anyone
  function checkAll(list) {
    var queue = list.slice();
    function next() { var r = queue.shift(); if (!r) return; check(r); setTimeout(next, 700); }
    for (var k = 0; k < 3; k++) next();
  }

  function load(refresh) {
    tbody.innerHTML = '<tr><td colspan="6" class="muted">Asking Wikipedia and Wikidata for official websites<span class="loading-dots"></span></td></tr>';
    fetch(cfg.suggestions + (refresh ? '?refresh=1' : '')).then(function (r) { return r.json(); }).then(function (data) {
      var saved = data.urls || [];
      var known = {};
      rows = [];
      saved.forEach(function (u) { known[u.url] = 1; rows.push(Object.assign({ source: 'expert' }, u)); });
      (data.suggestions || []).forEach(function (s) {
        if (known[s.url]) return;
        known[s.url] = 1;
        rows.push({ url: s.url, owner: s.owner, selected: s.selected, kind: s.kind, why: s.why, source: s.source, badges: [] });
      });
      render();
      checkAll(rows.filter(function (r) { return !r.badges || !r.badges.length; }));
    });
  }

  document.getElementById('add-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var inp = document.getElementById('add-url');
    var url = inp.value.trim();
    if (!url) return;
    if (!/^https?:\/\//i.test(url)) url = 'https://' + url;
    if (rows.some(function (r) { return r.url === url; })) { inp.value = ''; return; }
    var r = { url: url, owner: document.getElementById('add-owner').value || null, selected: true, source: 'expert', why: 'Added by you', badges: [] };
    rows.unshift(r);
    inp.value = '';
    check(r);
  });

  tbody.addEventListener('change', function (e) {
    var i = +e.target.dataset.i;
    if (e.target.classList.contains('sel')) { rows[i].selected = e.target.checked; render(); }
    if (e.target.classList.contains('owner-sel')) { rows[i].owner = e.target.value || null; }
  });
  tbody.addEventListener('click', function (e) {
    var b = e.target.closest('.rm');
    if (b) { rows.splice(+b.dataset.i, 1); render(); }
  });
  document.getElementById('refresh-sug').addEventListener('click', function () { load(true); });
  document.getElementById('launch-form').addEventListener('submit', function () {
    document.getElementById('urls_json').value = JSON.stringify(rows.map(function (r) {
      return { url: r.url, owner: r.owner, selected: r.selected, kind: r.kind, badges: r.badges, feeds: r.feeds,
               socials: r.socials || [], source: r.source };
    }));
    document.getElementById('launch-btn').disabled = true;
    document.getElementById('launch-btn').textContent = 'Saving…';
    document.dispatchEvent(new CustomEvent('urls:submit'));
  });

  load(false);
})();
