// "Ask Veillo": the chat assistant of the dashboard.
// The browser only sends the question (+ the last messages) to Flask (POST /p/<pid>/ask);
// Flask reads the run's results in MongoDB and asks Groq. The Groq key never reaches the browser.
(function () {
  var panel = document.getElementById('ask-panel');
  if (!panel) return;
  var openBtn = document.getElementById('ask-open'), closeBtn = document.getElementById('ask-close');
  var log = document.getElementById('ask-log'), form = document.getElementById('ask-form');
  var input = document.getElementById('ask-input'), sugg = document.getElementById('ask-sugg');
  var KEY = 'veillo-ask:' + panel.dataset.url;            // one conversation per market and update
  var history = [];
  var busy = false;

  // what the tables are called for people (shown under each answer: "Based on: ...")
  var NAMES = { kpis: 'headline numbers', share_of_voice: 'share of the conversation', trends: 'trends',
    rising_keywords: 'rising words', distinctive_keywords: 'typical words', aspect_matrix: 'opinion by subject',
    topics: 'topics', price_index: 'price comparison', price_matches: 'similar products', price_changes: 'price changes',
    swot: 'strengths & weaknesses', alerts: 'alerts', sources: 'publishers', social: 'social media',
    latest_report: 'weekly report' };

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  // a tiny, safe formatter: the text is escaped first, then **bold** and "- " bullet lists
  function format(text) {
    var html = '', list = false;
    esc(text).split(/\n+/).forEach(function (line) {
      line = line.trim().replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
      if (!line) return;
      var item = /^([-*•]|\d+[.)])\s+/.test(line);
      if (item && !list) { html += '<ul>'; list = true; }
      if (!item && list) { html += '</ul>'; list = false; }
      html += item ? '<li>' + line.replace(/^([-*•]|\d+[.)])\s+/, '') + '</li>' : '<p>' + line + '</p>';
    });
    return html + (list ? '</ul>' : '');
  }

  function add(role, text, meta) {
    var div = document.createElement('div');
    div.className = 'ask-msg ' + (role === 'user' ? 'me' : role === 'error' ? 'bot err' : 'bot');
    div.innerHTML = role === 'user' ? '<p>' + esc(text) + '</p>' : format(text);
    if (meta && meta.length) {
      var m = document.createElement('div');
      m.className = 'ask-src';
      m.textContent = 'Based on: ' + meta.map(function (u) { return NAMES[u] || u; }).join(', ');
      div.appendChild(m);
    }
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
  }

  function save() { try { sessionStorage.setItem(KEY, JSON.stringify(history.slice(-20))); } catch (e) {} }
  function restore() {
    try { history = JSON.parse(sessionStorage.getItem(KEY) || '[]'); } catch (e) { history = []; }
    history.forEach(function (m) { add(m.role, m.content, m.used); });
    if (history.length) sugg.hidden = true;
  }

  function setOpen(open) {
    panel.hidden = !open;
    openBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    openBtn.classList.toggle('on', open);
    if (open) { input.focus(); log.scrollTop = log.scrollHeight; }
  }

  function ask(question) {
    question = (question || '').trim();
    if (!question || busy) return;
    busy = true;
    sugg.hidden = true;
    add('user', question);
    var wait = add('bot', '…');
    wait.classList.add('typing');
    var sent = history.map(function (m) { return { role: m.role, content: m.content }; });
    fetch(panel.dataset.url, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.CSRF },
      body: JSON.stringify({ question: question, history: sent })
    }).then(function (r) {
      return r.json().catch(function () { return { error: 'The server answered with an error (' + r.status + ').' }; });
    }).then(function (res) {
      wait.remove();
      if (res.answer) {
        add('bot', res.answer, res.used);
        history.push({ role: 'user', content: question }, { role: 'assistant', content: res.answer, used: res.used });
        save();
      } else {
        add('error', res.error || 'Something went wrong.');
      }
    }).catch(function () {
      wait.remove();
      add('error', 'Veillo could not be reached. Is the server running?');
    }).then(function () { busy = false; input.focus(); });
  }

  openBtn.addEventListener('click', function () { setOpen(panel.hidden); });
  closeBtn.addEventListener('click', function () { setOpen(false); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !panel.hidden) setOpen(false); });
  sugg.addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (b) ask(b.textContent);
  });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var q = input.value;
    input.value = '';
    input.style.height = '';
    ask(q);
  });
  input.addEventListener('keydown', function (e) {           // Enter sends, Shift+Enter = new line
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  input.addEventListener('input', function () {
    input.style.height = '';
    input.style.height = Math.min(120, input.scrollHeight) + 'px';
  });
  restore();
})();
