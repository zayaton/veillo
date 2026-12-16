// Dashboard charts (Chart.js) + interactions: entity filter chips, sortable tables.
(function () {
  var D = window.DASH || { R: {}, colors: {}, entities: [] };
  var R = D.R;
  var charts = [];
  if (window.Chart) {
    Chart.defaults.font.family = '"Satoshi", "Segoe UI", sans-serif';
    Chart.defaults.font.size = 11;
    Chart.defaults.color = '#4A4C55';
    Chart.defaults.borderColor = '#EFECE5';
    Chart.defaults.plugins.legend.display = false;
    Chart.defaults.plugins.tooltip.backgroundColor = '#0D1630';
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 2;
    Chart.defaults.plugins.tooltip.titleFont = { weight: '600', size: 12 };
    Chart.defaults.plugins.tooltip.boxPadding = 4;
    Chart.defaults.animation.duration = 900;
    Chart.defaults.animation.easing = 'easeOutQuart';
    Chart.defaults.maintainAspectRatio = false;
  }
  function color(e) { return D.colors[e] || '#8A8FA0'; }
  function alpha(hex, a) {
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + a + ')';
  }
  function el(id) { return document.getElementById(id); }
  function make(id, cfg) { var c = el(id); if (!c || !window.Chart) return null; var ch = new Chart(c, cfg); charts.push(ch); return ch; }

  // ---------------------------------------------------------------- weekly series per entity
  function weekly(field) {
    var weeks = {}, by = {};
    (R.sentiment_timeline || []).forEach(function (r) {
      var w = (r.week || '').slice(0, 10); weeks[w] = 1;
      // opinion is shown from -100 to +100 (the data is -1..+1)
      (by[r.entity] = by[r.entity] || {})[w] = (field === 'rolling_sentiment' && r[field] != null) ? Math.round(100 * r[field]) : r[field];
    });
    var labels = Object.keys(weeks).sort();
    var sets = D.entities.filter(function (e) { return by[e]; }).map(function (e) {
      return { label: e, data: labels.map(function (w) { return by[e][w] == null ? (field === 'mentions' ? 0 : null) : by[e][w]; }),
        borderColor: color(e), backgroundColor: color(e), borderWidth: e === D.company ? 2.4 : 1.6,
        pointRadius: 0, pointHoverRadius: 4, tension: 0.25, spanGaps: true };
    });
    return { labels: labels.map(function (w) { var d = new Date(w); return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' }); }), datasets: sets };
  }
  var lineOpts = function (yTitle, ySuggest) {
    return { interaction: { mode: 'index', intersect: false },
      scales: { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 18 } },
                y: { title: { display: !!yTitle, text: yTitle }, suggestedMin: ySuggest ? ySuggest[0] : undefined,
                     suggestedMax: ySuggest ? ySuggest[1] : undefined, ticks: { precision: 0 } } } };
  };

  make('ch-mentions', { type: 'line', data: weekly('mentions'), options: lineOpts('articles and posts per week') });
  make('ch-sentiment', { type: 'line', data: weekly('rolling_sentiment'), options: lineOpts('opinion (−100 … +100)', [-50, 50]) });

  // ---------------------------------------------------------------- share of voice
  var sov = (R.share_of_voice || []).slice().sort(function (a, b) { return b.share - a.share; });
  make('ch-sov', { type: 'bar', data: {
      labels: sov.map(function (r) { return r.entity; }),
      datasets: [{ label: 'Share of the conversation', data: sov.map(function (r) { return +(100 * r.share).toFixed(1); }),
        backgroundColor: sov.map(function (r) { return color(r.entity); }), borderRadius: 2, barThickness: 18 }] },
    options: { indexAxis: 'y', scales: { x: { ticks: { callback: function (v) { return v + '%'; } } }, y: { grid: { display: false } } },
      plugins: { tooltip: { callbacks: { label: function (c) { var r = sov[c.dataIndex]; return ' ' + c.raw + '% · ' + r.mentions + ' articles and posts'; } } } } } });

  make('ch-sentdist', { type: 'bar', data: {
      labels: sov.map(function (r) { return r.entity; }),
      datasets: [['positive', '#128A6C'], ['neutral', '#C3C7D0'], ['negative', '#CF3B2B']].map(function (p) {
        return { label: p[0], backgroundColor: p[1], barThickness: 16,
          data: sov.map(function (r) { return r.mentions ? +(100 * r[p[0]] / r.mentions).toFixed(1) : 0; }) };
      }) },
    options: { indexAxis: 'y', scales: { x: { stacked: true, max: 100, ticks: { callback: function (v) { return v + '%'; } } }, y: { stacked: true, grid: { display: false } } },
      plugins: { legend: { display: true, position: 'top', align: 'end', labels: { boxWidth: 10, boxHeight: 10 } } } } });

  // ---------------------------------------------------------------- prices
  var pi = (R.price_index || []).filter(function (r) { return r.median_price != null; });
  make('ch-prices', { type: 'bar', data: {
      labels: pi.map(function (r) { return r.entity; }),
      datasets: [{ label: 'Typical price', data: pi.map(function (r) { return r.median_price; }),
        backgroundColor: pi.map(function (r) { return color(r.entity); }), borderRadius: 2, barThickness: 28 }] },
    options: { scales: { x: { grid: { display: false } } },
      plugins: { tooltip: { callbacks: { label: function (c) { var r = pi[c.dataIndex];
        return ' typical price ' + r.median_price + ' ' + (r.currency || '') + (r.index_vs_company ? ' · ' + r.index_vs_company + ' vs your 100' : '') + ' · ' + r.products + ' products'; } } } } } });

  // ---------------------------------------------------------------- KPI sparklines (all entities, mentions per week)
  document.querySelectorAll('canvas.spark').forEach(function (c) {
    var data = weekly(c.dataset.field || 'mentions');
    var sum = data.labels.map(function (_, i) {
      return data.datasets.reduce(function (s, d) { return s + (d.data[i] || 0); }, 0);
    });
    if (c.dataset.entity) {
      var d = data.datasets.find(function (x) { return x.label === c.dataset.entity; });
      sum = d ? d.data : [];
    }
    if (sum.length < 2 || !window.Chart) { c.style.display = 'none'; return; }
    new Chart(c, { type: 'line', data: { labels: data.labels, datasets: [{ data: sum, borderColor: c.dataset.color || '#2347D9',
      backgroundColor: alpha(c.dataset.color || '#2347D9', 0.12), fill: true, borderWidth: 1.5, pointRadius: 0, tension: 0.3 }] },
      options: { animation: false, plugins: { tooltip: { enabled: false } }, scales: { x: { display: false }, y: { display: false } } } });
  });

  // ---------------------------------------------------------------- entity chips: show/hide an entity in every chart
  document.querySelectorAll('.chip[data-entity]').forEach(function (chip) {
    chip.addEventListener('click', function () {
      var e = chip.dataset.entity;
      chip.classList.toggle('off');
      var hidden = chip.classList.contains('off');
      charts.forEach(function (ch) {
        if (ch.config.type === 'line') {
          ch.data.datasets.forEach(function (ds, i) { if (ds.label === e) ch.setDatasetVisibility(i, !hidden); });
        } else {
          var idx = ch.data.labels.indexOf(e);
          if (idx > -1 && ch.toggleDataVisibility) {
            if (ch.getDataVisibility(idx) === hidden) ch.toggleDataVisibility(idx);
          }
        }
        ch.update();
      });
      document.querySelectorAll('[data-row-entity="' + CSS.escape(e) + '"]').forEach(function (row) { row.classList.toggle('hidden', hidden); });
    });
  });

  // ---------------------------------------------------------------- sortable tables
  document.querySelectorAll('table.sortable').forEach(function (t) {
    t.querySelectorAll('th').forEach(function (th, col) {
      if (th.dataset.nosort !== undefined) return;
      th.classList.add('sortable');
      th.addEventListener('click', function () {
        var asc = !th.classList.contains('sorted-asc');
        t.querySelectorAll('th').forEach(function (h) { h.classList.remove('sorted-asc', 'sorted-desc'); });
        th.classList.add(asc ? 'sorted-asc' : 'sorted-desc');
        var body = t.tBodies[0];
        var rows = Array.prototype.slice.call(body.rows);
        rows.sort(function (a, b) {
          var x = a.cells[col], y = b.cells[col];
          var vx = x.dataset.v !== undefined ? x.dataset.v : x.textContent.trim();
          var vy = y.dataset.v !== undefined ? y.dataset.v : y.textContent.trim();
          var nx = parseFloat(vx), ny = parseFloat(vy);
          var r = (!isNaN(nx) && !isNaN(ny)) ? nx - ny : vx.localeCompare(vy);
          return asc ? r : -r;
        });
        rows.forEach(function (r) { body.appendChild(r); });
      });
    });
  });
})();
