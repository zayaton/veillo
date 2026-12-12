// Insights page: draws the charts planned by the LLM. Every number comes from the server
// (results tables of Spark job 2); this file only turns them into Chart.js charts.
// One function per chart type. Values are always written on the chart (datalabels plugin).
(function () {
  var list = window.INSIGHTS || [];
  if (!window.Chart || !list.length) return;
  var DL = window.ChartDataLabels;
  var GOOD = '#128A6C', BAD = '#CF3B2B', GREY = '#9AA0AE', INK = '#191C24';
  var PALETTE = ['#2F6FDB', '#16A085', '#8E5BD8', '#D99A1E', '#E4572E', '#1F9BB8', '#C0392B', '#5B6476'];
  var GROUPS = { news: '#2F6FDB', page: '#16A085', product: '#D99A1E' };

  function rgba(hex, a) {
    var n = parseInt((hex || '#9AA0AE').slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + a + ')';
  }
  function fmt(v, d, unit, signed) {
    if (v === null || v === undefined || isNaN(v)) return '–';
    var s = Number(v).toLocaleString('en-US', { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 });
    if (signed && v > 0) s = '+' + s;
    return s + (unit || '');
  }
  // on the chart itself only "%" is written; the full unit is in the tooltip
  function lab(u) { return u === '%' ? '%' : ''; }
  function maxAbs(a) { return a.reduce(function (m, v) { return v == null ? m : Math.max(m, Math.abs(v)); }, 0) || 1; }
  function grow(box, px) { if (box && px) box.style.height = Math.max(220, Math.min(560, px)) + 'px'; }

  var LABEL_FONT = { family: '"Satoshi", "Segoe UI", sans-serif', size: 10, weight: '600' };
  var legendTop = { display: true, position: 'top', align: 'end', labels: { boxWidth: 10, boxHeight: 10, padding: 10 } };
  var zeroGrid = { color: function (c) { return c.tick && c.tick.value === 0 ? '#9AA0AE' : '#EEF0F3'; } };

  // ------------------------------------------------------------------------------- builders
  var B = {};

  function circle(d, polar) {
    var s = d.series[0], total = s.values.reduce(function (a, b) { return a + (b || 0); }, 0) || 1;
    var colors = s.colors || d.labels.map(function (_, i) { return PALETTE[i % PALETTE.length]; });
    return { type: polar ? 'polarArea' : 'doughnut',
      data: { labels: d.labels, datasets: [{ data: s.values, backgroundColor: polar ? colors.map(function (c) { return rgba(c, 0.75); }) : colors,
        borderColor: '#fff', borderWidth: 2 }] },
      options: { cutout: polar ? undefined : '56%',
        scales: polar ? { r: { ticks: { display: false }, grid: { color: '#EEF0F3' } } } : undefined,
        plugins: { legend: { display: true, position: 'right', labels: { boxWidth: 10, boxHeight: 10, padding: 10 } },
          tooltip: { callbacks: { label: function (c) { return ' ' + c.label + ': ' + fmt(c.raw, d.decimals, d.unit); } } },
          datalabels: { color: polar ? INK : '#fff', font: { size: 11, weight: '700' },
            backgroundColor: polar ? 'rgba(255,255,255,.85)' : null, borderRadius: 2, padding: polar ? 2 : 0,
            formatter: function (v) { return v / total >= 0.04 ? fmt(v, d.decimals, lab(d.unit)) : ''; } } } } };
  };
  B.donut = function (d) { return circle(d, false); };
  B.polar = function (d) { return circle(d, true); };

  B.bar_h = function (d, box) {
    grow(box, 50 + d.labels.length * 28);
    var s = d.series[0];
    return { type: 'bar',
      data: { labels: d.labels, datasets: [{ label: s.name, data: s.values, backgroundColor: s.colors || '#2F6FDB',
        borderRadius: 2, barThickness: 16 }] },
      options: { indexAxis: 'y', layout: { padding: { right: 48 } },
        scales: { x: { grid: zeroGrid, ticks: { callback: function (v) { return fmt(v, 0, lab(d.unit)); } } }, y: { grid: { display: false } } },
        plugins: { tooltip: { callbacks: { label: function (c) { return ' ' + fmt(c.raw, d.decimals, d.unit); } } },
          datalabels: { anchor: 'end', align: 'end', color: INK, formatter: function (v) { return fmt(v, d.decimals, lab(d.unit)); } } } } };
  };

  B.diverging = function (d, box) {
    grow(box, 50 + d.labels.length * 28);
    var v = d.series[0].values, m = maxAbs(v) * 1.3;
    return { type: 'bar',
      data: { labels: d.labels, datasets: [{ label: d.series[0].name, data: v, borderRadius: 2, barThickness: 16,
        backgroundColor: v.map(function (x) { return x >= 0 ? GOOD : BAD; }) }] },
      options: { indexAxis: 'y', layout: { padding: { left: 8, right: 8 } },
        scales: { x: { min: -m, max: m, grid: zeroGrid, ticks: { callback: function (t) { return fmt(t, d.decimals > 1 ? 1 : 0, lab(d.unit), true); } } },
                  y: { grid: { display: false } } },
        plugins: { tooltip: { callbacks: { label: function (c) { return ' ' + fmt(c.raw, d.decimals, d.unit, true); } } },
          datalabels: { anchor: 'end', align: 'end', color: function (c) { return v[c.dataIndex] >= 0 ? GOOD : BAD; },
            formatter: function (x) { return fmt(x, d.decimals, lab(d.unit), true); } } } } };
  };

  B.stacked_100 = function (d, box) {
    grow(box, 70 + d.labels.length * 30);
    return { type: 'bar',
      data: { labels: d.labels, datasets: d.series.map(function (s, i) {
        return { label: s.name, data: s.values, backgroundColor: s.color || PALETTE[i % PALETTE.length], barThickness: 18 }; }) },
      options: { indexAxis: 'y',
        scales: { x: { stacked: true, max: 100, ticks: { callback: function (v) { return v + '%'; } } }, y: { stacked: true, grid: { display: false } } },
        plugins: { legend: legendTop,
          tooltip: { callbacks: { label: function (c) { return ' ' + c.dataset.label + ': ' + fmt(c.raw, 1, '%'); } } },
          datalabels: { color: function (c) { return c.dataset.label === 'neutral' ? INK : '#fff'; },
            formatter: function (v) { return v >= 7 ? fmt(v, 0, '%') : ''; } } } } };
  };

  function lastIndex(arr) { for (var i = arr.length - 1; i >= 0; i--) if (arr[i] !== null && arr[i] !== undefined) return i; return -1; }

  B.line = function (d, box, area) {
    var sets = d.series.map(function (s, i) {
      return { label: s.name, data: s.values, borderColor: s.color, backgroundColor: area ? rgba(s.color, 0.35) : s.color,
        fill: area ? (i === 0 ? 'origin' : '-1') : false, borderWidth: area ? 1.2 : 2, pointRadius: area ? 0 : 1.5,
        pointHoverRadius: 4, tension: 0.25, spanGaps: true };
    });
    return { type: 'line', data: { labels: d.labels, datasets: sets },
      options: { interaction: { mode: 'index', intersect: false }, layout: { padding: { right: 44, top: 6 } },
        scales: { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 18 } },
                  y: { stacked: !!area, grid: zeroGrid, beginAtZero: !!area } },
        plugins: { legend: legendTop,
          tooltip: { callbacks: { label: function (c) { return ' ' + c.dataset.label + ': ' + fmt(c.raw, d.decimals, d.unit); } } },
          datalabels: { align: 'right', anchor: 'center', offset: 4, color: function (c) { return c.dataset.borderColor; },
            display: function (c) { return c.dataIndex === lastIndex(c.dataset.data); },
            formatter: function (v, c) {
              if (!area) return fmt(v, d.decimals, lab(d.unit));
              var tot = 0; c.chart.data.datasets.forEach(function (ds, j) { if (j <= c.datasetIndex) tot += ds.data[c.dataIndex] || 0; });
              return c.datasetIndex === c.chart.data.datasets.length - 1 ? fmt(tot, 0) : '';
            } } } } };
  };
  B.area = function (d, box) { return B.line(d, box, true); };

  B.heatmap = function (d, box) {
    grow(box, 70 + d.rows.length * 46);
    var vals = d.cells.map(function (c) { return c.v; }), m = maxAbs(vals);
    function fill(v) {
      if (v === null || v === undefined) return '#F7F8FA';
      if (d.scale === 'volume') return rgba('#2F6FDB', 0.08 + 0.85 * v / m);
      return rgba(v >= 0 ? GOOD : BAD, 0.12 + 0.78 * Math.abs(v) / m);
    }
    function strong(v) { return v !== null && Math.abs(v) / m > 0.55; }
    return { type: 'matrix',
      data: { datasets: [{ data: d.cells.map(function (c) { return { x: c.col, y: c.row, v: c.v, n: c.n }; }),
        backgroundColor: function (c) { return fill(c.raw && c.raw.v); }, borderColor: '#fff', borderWidth: 1,
        width: function (c) { var a = c.chart.chartArea; return a ? a.width / d.cols.length - 2 : 10; },
        height: function (c) { var a = c.chart.chartArea; return a ? a.height / d.rows.length - 2 : 10; } }] },
      options: {
        scales: { x: { type: 'category', labels: d.cols, offset: true, position: 'top', grid: { display: false }, border: { display: false },
                       ticks: { autoSkip: false, maxRotation: 40 } },
                  y: { type: 'category', labels: d.rows, offset: true, grid: { display: false }, border: { display: false } } },
        plugins: { tooltip: { callbacks: { title: function () { return ''; },
            label: function (c) { return ' ' + c.raw.y + ' · ' + c.raw.x + ': ' + fmt(c.raw.v, d.decimals, d.unit, d.scale !== 'volume') + ' (' + c.raw.n + ' docs)'; } } },
          datalabels: { font: { size: 10, weight: '600' },
            color: function (c) { return strong(c.dataset.data[c.dataIndex].v) ? '#fff' : INK; },
            formatter: function (p) { return fmt(p.v, d.decimals, '', d.scale !== 'volume'); } } } } };
  };

  B.radar = function (d) {
    return { type: 'radar',
      data: { labels: d.labels, datasets: d.series.map(function (s) {
        return { label: s.name, data: s.values, borderColor: s.color, backgroundColor: rgba(s.color, 0.1), borderWidth: 1.8, pointRadius: 2 }; }) },
      options: { scales: { r: { beginAtZero: true, ticks: { display: false }, grid: { color: '#E4E6EB' }, angleLines: { color: '#E4E6EB' },
                                pointLabels: { font: { size: 11, weight: '500' } } } },
        plugins: { legend: legendTop,
          tooltip: { callbacks: { label: function (c) { return ' ' + c.dataset.label + ': ' + fmt(c.raw, d.decimals, d.unit); } } },
          // values written for the first entity only (the expert's company), the others in the tooltip
          datalabels: { color: function (c) { return c.dataset.borderColor; }, font: { size: 10, weight: '700' }, align: 'end', offset: 3,
            display: function (c) { return c.datasetIndex === 0; },
            formatter: function (v) { return v ? fmt(v, d.decimals) : ''; } } } } };
  };

  function xyOptions(d, extra) {
    return Object.assign({ layout: { padding: { top: 18, right: 28 } },
      scales: { x: { title: { display: true, text: d.x_label }, grid: zeroGrid },
                y: { title: { display: true, text: d.y_label }, grid: zeroGrid } } }, extra || {});
  }

  B.bubble = function (d) {
    var xs = d.points.map(function (p) { return p.x; }), ys = d.points.map(function (p) { return p.y; });
    var ym = maxAbs(ys) * 1.5;
    var o = xyOptions(d);
    o.scales.x.suggestedMin = 0; o.scales.x.suggestedMax = Math.max.apply(null, xs) * 1.25;
    o.scales.y.suggestedMin = Math.min(-ym * 0.3, Math.min.apply(null, ys) - ym * 0.3); o.scales.y.suggestedMax = Math.max.apply(null, ys) + ym * 0.4;
    o.plugins = { tooltip: { callbacks: { label: function (c) { var p = d.points[c.datasetIndex];
        return ' ' + p.label + ': ' + fmt(p.x, d.x_decimals, d.x_unit) + ', ' + fmt(p.y, d.y_decimals, d.y_unit) + (p.size != null ? ', ' + p.size + ' ' + d.r_label : ''); } } },
      datalabels: { anchor: 'end', align: 'top', offset: 2, color: INK, textAlign: 'center',
        formatter: function (v, c) { var p = d.points[c.datasetIndex];
          return [p.label, fmt(p.x, d.x_decimals, lab(d.x_unit)) + ' · ' + fmt(p.y, d.y_decimals, lab(d.y_unit), true)]; } } };
    return { type: 'bubble',
      data: { datasets: d.points.map(function (p) {
        return { label: p.label, data: [{ x: p.x, y: p.y, r: p.r || 8 }], backgroundColor: rgba(p.color, 0.55), borderColor: p.color, borderWidth: 1.5 }; }) },
      options: o };
  };

  B.scatter = function (d) {
    if (d.points.length && d.points[0].r && !d.points[0].group) {   // positioning shown as plain points
      var b = B.bubble(d); b.type = 'scatter';
      b.data.datasets.forEach(function (ds) { ds.pointRadius = 7; ds.pointHoverRadius = 9; });
      return b;
    }
    var groups = {};
    d.points.forEach(function (p) { (groups[p.group || ''] = groups[p.group || ''] || { color: p.color, pts: [] }).pts.push(p); });
    var o = xyOptions(d);
    o.plugins = { legend: legendTop,
      tooltip: { callbacks: { label: function (c) { var p = c.raw.p; return ' ' + p.label + ': ' + fmt(p.x, d.x_decimals, d.x_unit) + ', ' + fmt(p.y, d.y_decimals, d.y_unit); } } },
      datalabels: { align: 'top', offset: 3, color: function (c) { return c.dataset.borderColor; }, font: { size: 9, weight: '600' },
        formatter: function (v) { return fmt(v.y, d.y_decimals, lab(d.y_unit)); } } };
    return { type: 'scatter',
      data: { datasets: Object.keys(groups).map(function (g) {
        return { label: g, data: groups[g].pts.map(function (p) { return { x: p.x, y: p.y, p: p }; }),
          backgroundColor: rgba(groups[g].color, 0.7), borderColor: groups[g].color, pointRadius: 5, pointHoverRadius: 7 }; }) },
      options: o };
  };

  B.range = function (d, box) {
    grow(box, 60 + d.labels.length * 40);
    return { type: 'bar',
      data: { labels: d.labels, datasets: [
        { label: 'Lowest – highest', data: d.labels.map(function (_, i) { return [d.low[i], d.high[i]]; }), barThickness: 14, borderRadius: 7,
          backgroundColor: d.colors.map(function (c) { return rgba(c, 0.28); }), borderColor: d.colors, borderWidth: 1, borderSkipped: false,
          datalabels: { anchor: 'end', align: 'end', color: INK, formatter: function (v, c) { var i = c.dataIndex;
            return fmt(d.low[i], d.decimals) + ' – ' + fmt(d.high[i], d.decimals) + d.unit + '  (' + d.n[i] + ' products)'; } } },
        { type: 'line', label: 'Typical price', data: d.mid, showLine: false, pointRadius: 6, pointHoverRadius: 7, pointStyle: 'rectRot',
          backgroundColor: INK, borderColor: '#fff', borderWidth: 1.5,
          datalabels: { align: 'top', offset: 6, color: INK, formatter: function (v) { return 'typical ' + fmt(v, d.decimals); } } }] },
      options: { indexAxis: 'y', layout: { padding: { right: 150 } },
        scales: { x: { grid: zeroGrid, title: { display: true, text: 'Price' + d.unit } }, y: { grid: { display: false } } },
        plugins: { legend: legendTop,
          tooltip: { callbacks: { label: function (c) { var i = c.dataIndex;
            return c.datasetIndex ? ' typical ' + fmt(d.mid[i], 2, d.unit) : ' ' + fmt(d.low[i], 2) + ' – ' + fmt(d.high[i], 2, d.unit); } } } } } };
  };

  B.dumbbell = function (d, box) {
    grow(box, 70 + d.labels.length * 34);
    var a = d.a.values, b = d.b.values;
    function pts(s, other) {
      return { type: 'line', label: s.name, data: s.values, showLine: false, pointRadius: 6, pointHoverRadius: 7,
        backgroundColor: s.color, borderColor: '#fff', borderWidth: 1.5,
        datalabels: { color: s.color, offset: 6, align: function (c) { return s.values[c.dataIndex] < other[c.dataIndex] ? 'left' : 'right'; },
          formatter: function (v) { return fmt(v, d.decimals); } } };
    }
    return { type: 'bar',
      data: { labels: d.labels, datasets: [
        { label: 'gap', data: d.labels.map(function (_, i) { return [Math.min(a[i], b[i]), Math.max(a[i], b[i])]; }),
          backgroundColor: '#D5D8DF', barThickness: 3, datalabels: { display: false } },
        pts(d.a, b), pts(d.b, a)] },
      options: { indexAxis: 'y', layout: { padding: { left: 30, right: 40 } },
        scales: { x: { grid: zeroGrid, title: { display: !!d.unit, text: 'Price' + d.unit } }, y: { grid: { display: false } } },
        plugins: { legend: Object.assign({}, legendTop, { labels: Object.assign({}, legendTop.labels, { filter: function (i) { return i.text !== 'gap'; } }) }),
          tooltip: { filter: function (i) { return i.datasetIndex > 0; },
            callbacks: { label: function (c) { return ' ' + c.dataset.label + ': ' + fmt(c.raw, d.decimals, d.unit); } } } } } };
  };

  B.histogram = function (d) {
    return { type: 'bar',
      data: { labels: d.labels, datasets: d.series.map(function (s) {
        return { label: s.name, data: s.values, backgroundColor: s.color, barPercentage: 1, categoryPercentage: 0.94 }; }) },
      options: { scales: { x: { stacked: true, grid: { display: false }, title: { display: !!d.x_label, text: d.x_label } },
                           y: { stacked: true, ticks: { precision: 0 }, title: { display: true, text: 'products' } } },
        plugins: { legend: d.series.length > 1 ? legendTop : { display: false },
          datalabels: { color: '#fff', formatter: function (v) { return v ? v : ''; } } } } };
  };

  B.treemap = function (d) {
    var items = d.items, max = Math.max.apply(null, items.map(function (x) { return x.value; })) || 1;
    return { type: 'treemap', _noLabels: true,
      data: { datasets: [{ tree: items, key: 'value', spacing: 1, borderWidth: 0,
        backgroundColor: function (c) {
          if (c.type !== 'data') return 'transparent';
          var it = c.raw._data, base = GROUPS[it.group] || PALETTE[c.dataIndex % PALETTE.length];
          return rgba(base, 0.45 + 0.5 * it.value / max);
        },
        labels: { display: true, align: 'left', position: 'top', color: '#fff', overflow: 'hidden',
          font: [{ size: 11, weight: '600' }, { size: 10 }],
          formatter: function (c) { return [c.raw._data.label, fmt(c.raw.v, 0, d.unit)]; } } }] },
      options: { plugins: { legend: { display: false },
        tooltip: { callbacks: { title: function (i) { return i[0].raw._data.label; },
          label: function (c) { return ' ' + fmt(c.raw.v, 0, d.unit) + (c.raw._data.group ? ' · ' + c.raw._data.group : ''); } } } } } };
  };

  // ------------------------------------------------------------------------------- draw
  list.forEach(function (c, i) {
    var canvas = document.getElementById('ins-' + i);
    if (!canvas || !B[c.type]) return;
    var box = canvas.parentNode;
    try {
      var cfg = B[c.type](c.data, box);
      cfg.options = cfg.options || {};
      cfg.options.plugins = cfg.options.plugins || {};
      if (!cfg._noLabels && DL) {
        cfg.plugins = [DL];
        cfg.options.plugins.datalabels = Object.assign({ font: LABEL_FONT, clamp: true }, cfg.options.plugins.datalabels || {});
      }
      delete cfg._noLabels;
      new Chart(canvas, cfg);
    } catch (e) {
      box.innerHTML = '<div class="empty">This chart could not be drawn.</div>';
      if (window.console) console.error(c, e);
    }
  });
})();
