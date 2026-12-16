// Channels tab: source mix, social media, world map (SVG), pageviews + forecast, official figures.
(function () {
  var C = window.CHAN, D = window.DASH;
  if (!C || !window.Chart) return;
  function color(e) { return D.colors[e] || '#8A8FA0'; }
  function alpha(hex, a) { var n = parseInt(hex.slice(1), 16); return 'rgba(' + (n >> 16) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + a + ')'; }
  function fmt(v) { return v >= 1e9 ? (v / 1e9).toFixed(2) + ' B' : v >= 1e6 ? (v / 1e6).toFixed(1) + ' M' : v >= 1e4 ? (v / 1e3).toFixed(1) + ' K' : Math.round(v); }
  var grid = { color: '#EFECE5' };

  // ---------------------------------------------------------------- documents per channel
  var byPlat = {};
  (C.mix || []).forEach(function (r) { byPlat[r.platform] = (byPlat[r.platform] || 0) + r.docs; });
  var plats = Object.keys(byPlat).sort(function (a, b) { return byPlat[b] - byPlat[a]; });
  var el = document.getElementById('ch-mix');
  if (el && plats.length) {
    new Chart(el, { type: 'bar',
      data: { labels: plats.map(function (p) { return C.platLabels[p] || p; }),
              datasets: [{ data: plats.map(function (p) { return byPlat[p]; }), borderRadius: 1, barThickness: 16,
                           backgroundColor: plats.map(function (p) { return C.platColors[p] || '#888'; }) }] },
      options: { indexAxis: 'y', scales: { x: { grid: grid, title: { display: true, text: 'articles and posts' } }, y: { grid: { display: false } } },
        plugins: { tooltip: { callbacks: { label: function (c) { return ' ' + c.parsed.x + ' articles and posts'; } } } } } });
  }

  // ---------------------------------------------------------------- by kind of source
  var byType = {};
  (C.mix || []).forEach(function (r) { byType[r.source_type] = (byType[r.source_type] || 0) + r.docs; });
  var types = Object.keys(byType).sort(function (a, b) { return byType[b] - byType[a]; });
  var TYPE_COL = { page: '#0D1630', product: '#E0912B', news: '#2347D9', pdf: '#D9475A', social: '#12A27E', video: '#C4302B', filing: '#5B6476', upload: '#8E5BD8' };
  el = document.getElementById('ch-types');
  if (el && types.length) {
    new Chart(el, { type: 'doughnut',
      data: { labels: types.map(function (t) { return C.typeLabels[t] || t; }),
              datasets: [{ data: types.map(function (t) { return byType[t]; }), borderWidth: 2, borderColor: '#fff',
                           backgroundColor: types.map(function (t) { return TYPE_COL[t] || '#888'; }) }] },
      options: { cutout: '62%', plugins: { legend: { display: true, position: 'bottom', labels: { boxWidth: 10, padding: 12 } } } } });
  }

  // ---------------------------------------------------------------- social media
  el = document.getElementById('ch-social');
  if (el && (C.social || []).length) {
    var sp = []; C.social.forEach(function (r) { if (sp.indexOf(r.platform) < 0) sp.push(r.platform); });
    var ents = D.entities.filter(function (e) { return C.social.some(function (r) { return r.entity === e; }); });
    new Chart(el, { type: 'bar',
      data: { labels: sp.map(function (p) { return C.platLabels[p] || p; }),
              datasets: ents.map(function (e) {
                return { label: e, backgroundColor: color(e), borderRadius: 1, maxBarThickness: 22,
                         data: sp.map(function (p) { var r = C.social.filter(function (x) { return x.platform === p && x.entity === e; })[0]; return r ? r.posts : 0; }) };
              }) },
      options: { plugins: { legend: { display: true, position: 'bottom', labels: { boxWidth: 10 } } },
                 scales: { x: { grid: { display: false } }, y: { grid: grid, title: { display: true, text: 'posts' } } } } });
  }

  // ---------------------------------------------------------------- world map (SVG, Natural Earth shapes)
  var box = document.getElementById('world');
  if (box && (C.countries || []).length) {
    fetch(C.world).then(function (r) { return r.json(); }).then(function (W) {
      var docs = {}, info = {};
      C.countries.forEach(function (c) { var n = C.mapNames[c.country] || c.country; docs[n] = c.docs; info[n] = c; });
      var max = Math.max.apply(null, Object.values(docs));
      var lo = [251, 227, 217], mid = [18, 162, 126], hi = [122, 36, 18];
      function ramp(v) {       // log scale: a country with 1 article is still visible
        var t = Math.log(1 + v) / Math.log(1 + max), a = t < .5 ? lo : mid, b = t < .5 ? mid : hi, u = t < .5 ? t * 2 : (t - .5) * 2;
        return 'rgb(' + [0, 1, 2].map(function (i) { return Math.round(a[i] + (b[i] - a[i]) * u); }).join(',') + ')';
      }
      var paths = Object.keys(W.countries).map(function (n) {
        var has = docs[n] != null;
        return '<path d="' + W.countries[n] + '" class="' + (has ? 'ctry' : 'land') + '" data-n="' + n + '"' +
               (has ? ' fill="' + ramp(docs[n]) + '"' : '') + '></path>';
      }).join('');
      box.innerHTML = '<svg viewBox="' + W.viewBox + '" role="img" aria-label="Articles per publisher country">' + paths + '</svg><div class="map-tip hidden"></div>';
      var tip = box.querySelector('.map-tip');
      box.addEventListener('pointermove', function (e) {
        var p = e.target.closest('path.ctry');
        if (!p) { tip.classList.add('hidden'); return; }
        var c = info[p.dataset.n], r = box.getBoundingClientRect();
        tip.innerHTML = '<b>' + c.country + '</b> · ' + c.docs + ' article' + (c.docs > 1 ? 's' : '') +
          (c.top_entity ? '<br><span style="color:#aaa">most covered: ' + c.top_entity + '</span>' : '');
        tip.style.left = (e.clientX - r.left + 12) + 'px'; tip.style.top = (e.clientY - r.top + 12) + 'px';
        tip.classList.remove('hidden');
      });
      box.addEventListener('pointerleave', function () { tip.classList.add('hidden'); });
      if (window.gsap && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        gsap.from(box.querySelectorAll('path.ctry'), { opacity: 0, duration: 0.6, stagger: 0.02, ease: 'power1.out' });
      }
    });
  }

  // ---------------------------------------------------------------- pageviews + forecast
  el = document.getElementById('ch-views');
  var views = (C.series || []).filter(function (r) { return r.metric === 'pageviews'; });
  if (el && views.length) {
    var days = []; views.forEach(function (r) { var d = String(r.date).slice(0, 10); if (days.indexOf(d) < 0) days.push(d); });
    days.sort();
    var last = new Date(days[days.length - 1]), future = [];
    for (var i = 1; i <= 30; i++) { var d = new Date(last.getTime() + i * 864e5); future.push(d.toISOString().slice(0, 10)); }
    var labels = days.concat(future), sets = [];
    D.entities.forEach(function (e) {
      var by = {}; views.forEach(function (r) { if (r.entity === e) by[String(r.date).slice(0, 10)] = r.value; });
      if (!Object.keys(by).length) return;
      var raw = days.map(function (d) { return by[d] == null ? null : by[d]; }), smooth = raw.map(function (v, i) {
        var w = raw.slice(Math.max(0, i - 6), i + 1).filter(function (x) { return x != null; });
        return w.length ? w.reduce(function (a, b) { return a + b; }, 0) / w.length : null;
      });
      sets.push({ label: e, data: smooth.concat(future.map(function () { return null; })), borderColor: color(e),
        backgroundColor: alpha(color(e), 0.08), borderWidth: e === D.company ? 2.4 : 1.6, pointRadius: 0, tension: 0.3 });
      var s = (C.summary || []).filter(function (r) { return r.metric === 'pageviews' && r.entity === e; })[0];
      if (s && s.slope_per_day != null && s.forecast_30d != null) {
        var start = s.forecast_30d - 15.5 * s.slope_per_day;
        var fc = days.map(function (_, i) { return i === days.length - 1 ? smooth[i] : null; })
          .concat(future.map(function (_, i) { return Math.max(0, start + (i + 1) * s.slope_per_day); }));
        sets.push({ label: e + ' (forecast)', data: fc, borderColor: color(e), borderDash: [5, 4], borderWidth: 1.4,
          pointRadius: 0, spanGaps: true, fill: false });
      }
    });
    new Chart(el, { type: 'line', data: { labels: labels, datasets: sets },
      options: { interaction: { mode: 'index', intersect: false },
        plugins: { legend: { display: true, position: 'bottom', labels: { boxWidth: 10, filter: function (i) { return i.text.indexOf('forecast') < 0; } } },
                   tooltip: { callbacks: { label: function (c) { return c.parsed.y == null ? null : ' ' + c.dataset.label + ': ' + Math.round(c.parsed.y) + ' views/day'; } } } },
        scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 9 } }, y: { grid: grid, title: { display: true, text: 'visits per day' } } } } });
  }

  // ---------------------------------------------------------------- official figures
  el = document.getElementById('ch-fin');
  var fin = C.financials || [];
  if (el && fin.length) {
    var metric = fin.some(function (f) { return f.metric === 'revenue_year'; }) ? 'revenue_year' : 'revenue_quarter';
    var rows = fin.filter(function (f) { return f.metric === metric; });
    var periods = []; rows.forEach(function (f) { var p = String(f.period_end).slice(0, 10); if (periods.indexOf(p) < 0) periods.push(p); });
    periods.sort(); periods = periods.slice(-8);
    var fe = D.entities.filter(function (e) { return rows.some(function (f) { return f.entity === e; }); });
    var unit = rows[0] ? rows[0].unit : '';
    new Chart(el, { type: 'bar',
      data: { labels: periods.map(function (p) { return metric === 'revenue_year' ? 'FY ' + p.slice(0, 4) : p.slice(0, 7); }),
              datasets: fe.map(function (e) {
                return { label: e, backgroundColor: color(e), borderRadius: 1, maxBarThickness: 26,
                  data: periods.map(function (p) { var r = rows.filter(function (f) { return f.entity === e && String(f.period_end).slice(0, 10) === p; })[0]; return r ? r.value : null; }) };
              }) },
      options: { plugins: { legend: { display: true, position: 'bottom', labels: { boxWidth: 10 } },
                            tooltip: { callbacks: { label: function (c) { return ' ' + c.dataset.label + ': ' + fmt(c.parsed.y) + ' ' + unit; } } } },
                 scales: { x: { grid: { display: false } }, y: { grid: grid, ticks: { callback: function (v) { return fmt(v); } },
                           title: { display: true, text: (metric === 'revenue_year' ? 'yearly revenue' : 'quarterly revenue') + ' (' + unit + ')' } } } } });
  }
})();
