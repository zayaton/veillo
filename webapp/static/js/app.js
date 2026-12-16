/* Veillo motion layer: loaded on every page after GSAP, ScrollTrigger, SplitText and Lenis.

   Libraries (all served from /static/js/vendor, no CDN at run time):
     GSAP + ScrollTrigger + SplitText  github.com/greensock/GSAP        (animation engine)
     Lenis                             github.com/darkroomengineering/lenis (smooth scrolling)
   React Bits (github.com/DavidHDev/react-bits) components are React; Veillo is Flask + Jinja,
   so the ones we use are re-written here in plain JavaScript with the same idea and GSAP:
     SplitText      -> splitHeadings()   lines slide up from a mask
     CountUp        -> countUp()         numbers count from 0 when they appear
     SpotlightCard  -> spotlight()       a soft light follows the mouse on cards
     Magnet         -> magnet()          a button is pulled toward the cursor
     DecryptedText  -> decrypt()         text resolves from random characters
     AnimatedList   -> revealOnScroll()  rows / cards appear one after the other
   Rule: motion explains (what is new, what changed, where to look); it never blocks reading.
   Everything is skipped when the user asks the OS for reduced motion. */
(function () {
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var hasGsap = !!window.gsap;
  if (reduce || !hasGsap) { document.documentElement.classList.add('no-motion'); }
  if (hasGsap) {
    if (window.ScrollTrigger) gsap.registerPlugin(ScrollTrigger);
    if (window.SplitText) gsap.registerPlugin(SplitText);
  }
  var Veillo = window.Veillo = {};

  /* ---------------------------------------------------------------- Lenis smooth scroll */
  function smoothScroll() {
    if (reduce || !window.Lenis) return null;
    var lenis = new Lenis({
      duration: 1.05, smoothWheel: true, wheelMultiplier: 1,
      // scrollable boxes keep their own native scroll (tables, the live log, menus)
      prevent: function (node) {
        return !!(node.closest && node.closest('.t-scroll, .log, .dd-menu, .rep-list, .ins-table, .side, [data-lenis-prevent]'));
      }
    });
    if (hasGsap && window.ScrollTrigger) {
      lenis.on('scroll', ScrollTrigger.update);
      gsap.ticker.add(function (t) { lenis.raf(t * 1000); });
      gsap.ticker.lagSmoothing(0);
    } else {
      (function raf(t) { lenis.raf(t); requestAnimationFrame(raf); })(0);
    }
    // in-page anchors scroll smoothly too
    document.addEventListener('click', function (e) {
      var a = e.target.closest('a[href^="#"]');
      if (!a || a.getAttribute('href').length < 2) return;
      var target = document.querySelector(a.getAttribute('href'));
      if (target) { e.preventDefault(); lenis.scrollTo(target, { offset: -70 }); }
    });
    return lenis;
  }

  /* ---------------------------------------------------------------- SplitText (React Bits) */
  function splitHeadings(root) {
    if (reduce || !hasGsap || !window.SplitText) return;
    (root || document).querySelectorAll('[data-split], .page-head h1').forEach(function (el) {
      if (el.dataset.splitDone) return;
      el.dataset.splitDone = '1';
      var split = SplitText.create(el, { type: 'lines', mask: 'lines', linesClass: 'split-line' });
      gsap.from(split.lines, { yPercent: 105, duration: 0.9, ease: 'expo.out', stagger: 0.08,
        delay: parseFloat(el.dataset.delay || 0) });
    });
  }

  /* ---------------------------------------------------------------- CountUp (React Bits) */
  var NUM = /([-+−]?)(\d[\d\s,]*(?:[.,]\d+)?)/;
  function countUp(el, opts) {
    if (el.dataset.counted) return;
    var text = el.textContent;
    var m = NUM.exec(text);
    if (!m) return;
    el.dataset.counted = '1';
    var raw = m[2].replace(/\s/g, '');
    var sep = /\d\s\d/.test(m[2]) ? ' ' : (/\d,\d{3}/.test(m[2]) && !/\.\d/.test(m[2]) ? ',' : '');
    if (sep === ',') raw = raw.replace(/,/g, '');
    var decimals = (raw.split(/[.,]/)[1] || '').length;
    var target = parseFloat(raw.replace(',', '.'));
    if (!isFinite(target) || reduce || !hasGsap) return;
    var before = text.slice(0, m.index) + m[1], after = text.slice(m.index + m[0].length);
    var obj = { v: 0 };
    function fmt(v) {
      var s = v.toFixed(decimals);
      if (sep) { var p = s.split('.'); p[0] = p[0].replace(/\B(?=(\d{3})+(?!\d))/g, sep); s = p.join('.'); }
      return before + s + after;
    }
    el.textContent = fmt(0);
    gsap.to(obj, { v: target, duration: (opts && opts.duration) || 1.4, ease: 'power3.out',
      onUpdate: function () { el.textContent = fmt(obj.v); },
      onComplete: function () { el.textContent = text; },
      scrollTrigger: opts && opts.now ? null : { trigger: el, start: 'top 92%', once: true } });
  }
  Veillo.countUp = countUp;

  /* ---------------------------------------------------------------- SpotlightCard (React Bits) */
  function spotlight(sel) {
    document.querySelectorAll(sel).forEach(function (el) {
      el.classList.add('spot');
      el.addEventListener('pointermove', function (e) {
        var r = el.getBoundingClientRect();
        el.style.setProperty('--mx', (e.clientX - r.left) + 'px');
        el.style.setProperty('--my', (e.clientY - r.top) + 'px');
      });
    });
  }

  /* ---------------------------------------------------------------- Magnet (React Bits) */
  function magnet() {
    if (reduce || !hasGsap) return;
    document.querySelectorAll('[data-magnet]').forEach(function (el) {
      var strength = parseFloat(el.dataset.magnet) || 0.25;
      var xTo = gsap.quickTo(el, 'x', { duration: 0.5, ease: 'power3' });
      var yTo = gsap.quickTo(el, 'y', { duration: 0.5, ease: 'power3' });
      el.addEventListener('pointermove', function (e) {
        var r = el.getBoundingClientRect();
        xTo((e.clientX - r.left - r.width / 2) * strength);
        yTo((e.clientY - r.top - r.height / 2) * strength);
      });
      el.addEventListener('pointerleave', function () { xTo(0); yTo(0); });
    });
  }

  /* ---------------------------------------------------------------- DecryptedText (React Bits) */
  var GLYPHS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#%&/<>=+';
  function decrypt(el) {
    var final = el.dataset.text || el.textContent;
    el.dataset.text = final;
    if (reduce) { el.textContent = final; return; }
    var frame = 0, total = Math.max(18, final.length * 1.6);
    el.classList.add('decrypt');
    (function tick() {
      var done = Math.floor((frame / total) * final.length);
      var out = '';
      for (var i = 0; i < final.length; i++) {
        var ch = final[i];
        out += (i < done || ch === ' ' || ch === '·') ? ch : GLYPHS[(Math.random() * GLYPHS.length) | 0];
      }
      el.textContent = out;
      if (frame++ < total) setTimeout(tick, 28); else el.textContent = final;
    })();
  }
  Veillo.decrypt = decrypt;

  /* ---------------------------------------------------------------- AnimatedList / reveals */
  function revealOnScroll() {
    if (reduce || !hasGsap) return;
    var first = document.querySelectorAll('.page-head .t p, .page-head .actions, .page-head .kicker');
    if (first.length) gsap.from(first, { y: 10, autoAlpha: 0, duration: 0.6, ease: 'power2.out', stagger: 0.06, delay: 0.15 });
    var blocks = gsap.utils.toArray(
      '.main > .kpis, .main > .mon-bar, .main .panel, .main .src-card, .main .chips, .ld-rail li, .ld-counters > div, .main .swot .quad');
    if (!blocks.length) blocks = null;
    if (blocks && !window.ScrollTrigger) { gsap.from(blocks, { y: 14, autoAlpha: 0, stagger: 0.03, duration: 0.5 }); return; }
    if (blocks) ScrollTrigger.batch(blocks, {
      start: 'top 94%', once: true,
      onEnter: function (batch) {
        gsap.fromTo(batch, { y: 18, autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: 0.7, ease: 'expo.out', stagger: 0.05,
          clearProps: 'transform' });
      }
    });
    // rows of lists appear one after the other (alerts, SWOT items, highlights, documents)
    var rows = document.querySelectorAll('.alert-row, .swot-item, .hl-list li, .doc-item, .insight');
    if (!rows.length || !window.ScrollTrigger) return;
    rows.forEach(function (row) { row.style.opacity = 0; });
    ScrollTrigger.batch('.alert-row, .swot-item, .hl-list li, .doc-item, .insight', {
      start: 'top 96%', once: true,
      onEnter: function (batch) {
        gsap.fromTo(batch, { x: -8, autoAlpha: 0 }, { x: 0, autoAlpha: 1, duration: 0.45, ease: 'power2.out', stagger: 0.04 });
      }
    });
  }

  /* ---------------------------------------------------------------- small UI behaviours */
  function sidebarIndicator() {
    var side = document.querySelector('.side');
    if (!side || reduce || !hasGsap) return;
    var on = side.querySelector('a.item.on');
    if (on) gsap.from(on, { backgroundColor: 'rgba(13,22,48,0)', color: '#465066', duration: 0.6, ease: 'power2.out' });
  }

  function flash() {
    if (reduce || !hasGsap || !document.querySelector('.flash')) return;
    gsap.from('.flash', { y: -10, autoAlpha: 0, duration: 0.5, ease: 'back.out(2)' });
  }

  document.addEventListener('DOMContentLoaded', function () {
    Veillo.lenis = smoothScroll();
    // split the headings once the web fonts are there (line breaks depend on the font)
    (document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve()).then(function () { splitHeadings(); });
    revealOnScroll();
    document.querySelectorAll('.kpi .k-v, .ind-tile b, .profile dd, [data-count]').forEach(function (el) { countUp(el); });
    document.querySelectorAll('[data-decrypt]').forEach(decrypt);

    magnet();
    sidebarIndicator();
    flash();
  });
})();
