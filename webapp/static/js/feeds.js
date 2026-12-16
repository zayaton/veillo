// "Newspapers you trust": the expert's own news feeds (RSS), plus the newspapers that write most
// about the market (found with one news search). Each feed is checked: name, articles, last article.
(function () {
  var cfg = window.URLS_CFG;
  var list = document.getElementById('feed-list');
  if (!list) return;
  var feeds = (cfg.feeds || []).map(function (f) { return Object.assign({ origin: 'saved' }, f); });
  var suggested = [];

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]; }); }
  function post(url, body) {
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.CSRF },
      body: JSON.stringify(body) }).then(function (r) { return r.json(); });
  }
  function ago(d) {
    if (!d) return 'no date';
    var days = Math.round((Date.now() - new Date(d).getTime()) / 864e5);
    return days <= 0 ? 'today' : days === 1 ? 'yesterday' : days < 31 ? days + ' days ago' : d;
  }
  function fresh(d) {
    if (!d) return 'warn';
    var days = (Date.now() - new Date(d).getTime()) / 864e5;
    return days < 8 ? 'good' : days < 45 ? 'warn' : 'bad';
  }
  function has(url) { return feeds.some(function (f) { return f.url === url; }); }

  function card(f, i, kind) {
    if (f.checking) {
      return '<div class="feed-card checking"><span class="feed-ic"></span><div class="feed-b"><b>' + esc(f.input) + '</b>' +
        '<span class="muted small">looking for its news feed<span class="loading-dots"></span></span></div></div>';
    }
    var on = kind === 'sug' ? false : f.selected !== false;
    return '<div class="feed-card ' + (kind === 'sug' ? 'sug' : on ? 'on' : 'off') + '" data-i="' + i + '" data-kind="' + kind + '">' +
      '<span class="feed-ic">' + esc((f.title || f.site || '?').charAt(0).toUpperCase()) + '</span>' +
      '<div class="feed-b"><b>' + esc(f.title || f.site) + '</b>' +
      '<span class="feed-meta"><span>' + esc(f.site || '') + '</span>' +
      (f.items != null ? '<span>' + f.items + ' latest articles</span>' : '') +
      '<span class="pill ' + fresh(f.latest) + '">last one ' + esc(ago(f.latest)) + '</span></span>' +
      (kind === 'sug' && f.why ? '<span class="feed-why">' + esc(f.why) + '</span>' : '') +
      ((f.sample || []).length ? '<span class="feed-sample">“' + esc(f.sample[0]) + '”</span>' : '') +
      '</div>' +
      (kind === 'sug' ? '<button type="button" class="btn sm" data-act="keep">+ Follow</button>'
        : '<label class="switch-t" title="Read this feed"><input type="checkbox" data-act="toggle"' + (on ? ' checked' : '') + '><i></i></label>' +
          '<button type="button" class="icon-btn" data-act="remove" title="Remove">×</button>') +
      '</div>';
  }

  function render(animate) {
    var sug = suggested.filter(function (s) { return !has(s.url); });
    var html = feeds.map(function (f, i) { return card(f, i, 'mine'); }).join('');
    if (sug.length) {
      html += '<div class="feed-sep">Suggested: they write most about your market</div>' +
        sug.map(function (f) { return card(f, suggested.indexOf(f), 'sug'); }).join('');
    }
    list.innerHTML = html || '<div class="empty"><b>No news feed yet</b>Add a newspaper or a trade magazine above.</div>';
    var n = feeds.filter(function (f) { return !f.checking && f.selected !== false; }).length;
    document.getElementById('feed-count').textContent = n ? n + ' followed' : '';
    var s = document.getElementById('s-feeds');
    if (s) s.textContent = n;
    if (animate && window.gsap) gsap.from(list.children, { y: 12, autoAlpha: 0, duration: 0.4, stagger: 0.05, ease: 'power3.out' });
  }

  list.addEventListener('click', function (e) {
    var b = e.target.closest('[data-act]');
    if (!b || b.dataset.act === 'toggle') return;
    var c = b.closest('.feed-card'), i = +c.dataset.i;
    if (b.dataset.act === 'keep') {
      feeds.push(Object.assign({}, suggested[i], { selected: true, origin: 'suggested' }));
    } else if (b.dataset.act === 'remove') {
      feeds.splice(i, 1);
    }
    render();
  });
  list.addEventListener('change', function (e) {
    if (e.target.dataset.act !== 'toggle') return;
    feeds[+e.target.closest('.feed-card').dataset.i].selected = e.target.checked;
    render();
  });

  document.getElementById('feed-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var input = document.getElementById('feed-url');
    var v = input.value.trim();
    if (!v) return;
    input.value = '';
    var row = { checking: true, input: v };
    feeds.push(row);
    render();
    post(cfg.feedCheck, { url: v }).then(function (d) {
      var i = feeds.indexOf(row);
      if (d.ok && has(d.url)) {
        feeds.splice(i, 1);
        window.toast && window.toast('You already follow this feed.');
      } else if (d.ok) {
        feeds[i] = Object.assign(d, { selected: true, origin: 'expert' });
      } else {
        feeds.splice(i, 1);
        window.toast && window.toast((d.error || 'No news feed found') + ': ' + v, 'bad');
      }
      render();
    }).catch(function () { feeds.splice(feeds.indexOf(row), 1); render(); });
  });

  function loadSuggestions(refresh) {
    var btn = document.getElementById('feed-refresh');
    btn.disabled = true;
    fetch(cfg.feedSuggest + (refresh ? '?refresh=1' : '')).then(function (r) { return r.json(); }).then(function (d) {
      suggested = d.suggestions || [];
    }).catch(function () { suggested = []; }).then(function () { btn.disabled = false; render(true); });
  }
  document.getElementById('feed-refresh').addEventListener('click', function () {
    list.insertAdjacentHTML('beforeend', '<div class="feed-sep">Searching the news again<span class="loading-dots"></span></div>');
    loadSuggestions(true);
  });

  document.getElementById('launch-form').addEventListener('submit', function () {
    document.getElementById('feeds_json').value = JSON.stringify(feeds.filter(function (f) { return !f.checking; }));
  });

  render();
  loadSuggestions(false);
})();
