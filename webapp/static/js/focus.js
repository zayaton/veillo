/* "What matters most to you?" and "Topics you care about": written for the expert's industry.
   When the industry and the goal are filled in, we ask the server (Groq) for suggestions; the expert
   ticks what they want, adds their own, or asks again. Everything lives in the hidden focus_json field. */
(function () {
  var field = document.getElementById('focus_json');
  if (!field) return;
  var ask = document.getElementById('fc-ask');
  var prioBox = document.getElementById('fc-prio');
  var topicBox = document.getElementById('fc-topics');
  var state;
  try { state = JSON.parse(field.value || '{}') || {}; } catch (e) { state = {}; }
  state.priorities = state.priorities || [];
  state.topics = state.topics || [];
  var askedFor = state.priorities.length ? key() : null;   // what the current suggestions were made for

  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function val(id) { var e = document.getElementById(id); return e ? e.value.trim() : ''; }
  function key() { return (val('domain') + '|' + val('goal')).toLowerCase(); }
  function save() { field.value = JSON.stringify(state); }

  function empty(box, text) {
    box.innerHTML = '<div class="fc-empty">' + text + '</div>';
  }

  function render(animate) {
    if (!state.priorities.length) {
      empty(prioBox, 'Tell us your industry and your goal above: we suggest what usually matters in that market.');
    } else {
      prioBox.innerHTML = state.priorities.map(function (p, i) {
        return '<label class="np-tile' + (p.mine ? ' mine' : '') + '"><input type="checkbox" data-k="priorities" data-i="' + i + '"' + (p.on ? ' checked' : '') + '>' +
          '<span>' + esc(p.label) + (p.mine ? '<i class="fc-x" data-k="priorities" data-i="' + i + '" title="Remove">×</i>' : '') + '</span></label>';
      }).join('');
    }
    if (!state.topics.length) {
      empty(topicBox, 'Topics appear here with the words we look for in every article and post.');
    } else {
      topicBox.innerHTML = state.topics.map(function (t, i) {
        var words = (t.words || []).filter(function (w) { return w.toLowerCase() !== t.label.toLowerCase(); });
        return '<label class="np-chip fc-chip" title="' + esc(words.join(', ')) + '"><input type="checkbox" data-k="topics" data-i="' + i + '"' + (t.on ? ' checked' : '') + '>' +
          '<span><b>' + esc(t.label) + '</b><small>' + esc(words.slice(0, 4).join(' · ')) + (words.length > 4 ? ' +' + (words.length - 4) : '') + '</small>' +
          (t.mine ? '<i class="fc-x" data-k="topics" data-i="' + i + '" title="Remove">×</i>' : '') + '</span></label>';
      }).join('');
    }
    save();
    if (animate && window.gsap) {
      gsap.from(prioBox.querySelectorAll('.np-tile'), { y: 14, autoAlpha: 0, duration: 0.45, stagger: 0.05, ease: 'power3.out' });
      gsap.from(topicBox.querySelectorAll('.np-chip'), { y: 10, autoAlpha: 0, duration: 0.4, stagger: 0.04, delay: 0.15, ease: 'power3.out' });
    }
    stale();
  }

  function onClick(e) {
    var x = e.target.closest('.fc-x');
    if (x) {
      e.preventDefault();
      state[x.dataset.k].splice(+x.dataset.i, 1);
      render();
      return;
    }
  }
  function onChange(e) {
    var c = e.target;
    if (c.dataset && c.dataset.k) { state[c.dataset.k][+c.dataset.i].on = c.checked; save(); }
  }
  [prioBox, topicBox].forEach(function (b) { b.addEventListener('click', onClick); b.addEventListener('change', onChange); });

  // the industry or the goal changed since the suggestions were made: invite to ask again
  function stale() {
    var ready = val('domain') && val('goal');
    ask.disabled = !ready;
    ask.classList.toggle('pulse', !!(ready && askedFor !== null && askedFor !== key()));
    ask.querySelector('.fc-ask-t').textContent = !state.priorities.length || askedFor === null ? 'Suggest for my market'
      : askedFor !== key() ? 'Your market changed: suggest again' : 'Suggest again';
  }

  function skeleton() {
    prioBox.innerHTML = new Array(7).join('<div class="fc-skel"></div>');
    topicBox.innerHTML = new Array(9).join('<div class="fc-skel sm"></div>');
  }

  function comps() {
    return Array.prototype.map.call(document.querySelectorAll('input[name=comp_name]'), function (i) { return i.value.trim(); }).filter(Boolean);
  }

  function suggest() {
    if (ask.disabled || ask.classList.contains('busy')) return;
    ask.classList.add('busy');
    ask.querySelector('.fc-ask-t').textContent = 'Reading your market…';
    var keepP = state.priorities.filter(function (p) { return p.mine; });
    var keepT = state.topics.filter(function (t) { return t.mine; });
    skeleton();
    var k = key();
    fetch(ask.dataset.url, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.CSRF },
      body: JSON.stringify({ domain: val('domain'), goal: val('goal'), context: val('context'), company: val('company_name'),
        region: val('region'), competitors: comps(), keywords: val('keywords').split(',').map(function (s) { return s.trim(); }).filter(Boolean) })
    }).then(function (r) { return r.json(); }).then(function (d) {
      state.source = d.source;
      state.priorities = (d.priorities || []).map(function (p, i) { return { label: p.label, base: p.base, on: i < 3 }; }).concat(keepP);
      state.topics = (d.topics || []).map(function (t) { return { label: t.label, words: t.words, base: t.base, on: true }; }).concat(keepT);
      askedFor = k;
      if (d.source !== 'groq') window.toast && window.toast('Our assistant is busy: here are the general suggestions. Try again in a minute.');
    }).catch(function () {
      window.toast && window.toast('Could not get suggestions. Check your connection and try again.');
    }).then(function () {
      ask.classList.remove('busy');
      render(true);
    });
  }
  ask.addEventListener('click', suggest);

  // first time: ask as soon as both the industry and the goal are written
  ['domain', 'goal'].forEach(function (id) {
    var el = document.getElementById(id);
    el.addEventListener('input', stale);
    el.addEventListener('change', function () { if (!state.priorities.length && val('domain') && val('goal')) suggest(); });
  });

  // the expert's own priorities and topics
  Array.prototype.forEach.call(document.querySelectorAll('.fc-add'), function (row) {
    var inputs = row.querySelectorAll('input');
    function add() {
      var label = inputs[0].value.trim();
      if (!label) return;
      if (row.dataset.for === 'prio') {
        state.priorities.push({ label: label, base: ['market'], on: true, mine: true });
      } else {
        var words = (inputs[1] ? inputs[1].value : '').split(',').map(function (s) { return s.trim().toLowerCase(); }).filter(Boolean);
        state.topics.push({ label: label, words: [label.toLowerCase()].concat(words), base: 'market', on: true, mine: true });
      }
      Array.prototype.forEach.call(inputs, function (i) { i.value = ''; });
      render();
      var box = row.dataset.for === 'prio' ? prioBox : topicBox;
      if (window.gsap) gsap.from(box.lastElementChild, { scale: 0.9, autoAlpha: 0, duration: 0.35, ease: 'back.out(2)' });
    }
    row.querySelector('button').addEventListener('click', add);
    Array.prototype.forEach.call(inputs, function (i) {
      i.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); add(); } });
    });
  });

  document.querySelector('form.np').addEventListener('submit', save);
  render();
})();
