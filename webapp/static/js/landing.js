/* Landing page motion (on top of app.js).
   - ScrollVelocity (React Bits): two marquee rows drift sideways; scrolling speeds them up
   - AnimatedList (React Bits): the hero's findings arrive one by one
   - ScrollTrigger: the "How it works" progress bar follows the reading, the nav turns solid */
(function () {
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ---------------------------------------------------------------- nav
  var nav = document.querySelector('.lp-nav');
  function navState() { nav.classList.toggle('solid', window.scrollY > 40); }
  window.addEventListener('scroll', navState, { passive: true });
  navState();

  // ---------------------------------------------------------------- hero: findings arrive one by one (AnimatedList)
  var LINES = [
    ['#CC3A2A', '%', '<b>Saucony</b> cut the price of 12 running shoes, up to −30%.', 'Prices · saucony.com'],
    ['#2347D9', 'N', '<b>On Running</b> was in 48 US articles this week, twice as many as usual.', 'Press · Google News'],
    ['#11855F', '+', 'Customers praise <b>your</b> comfort, but complain about delivery times.', 'Opinions · reviews and social media'],
    ['#2347D9', '!', '<b>Allbirds</b> launched a new trail shoe at $135.', 'Launches · allbirds.com'],
    ['#8E5BD8', '↗', 'Interest in <b>Saucony</b> grew 15% this month.', 'Public interest · Wikipedia'],
    ['#0D1630', '€', '<b>On Running</b> revenue: 3.0 B, +30% in a year.', 'Official figures · annual report'],
    ['#2347D9', 'N', 'You lead the conversation with <b>31%</b> of all mentions.', 'Press and social media']
  ];
  var feed = document.getElementById('feed'), k = 0;
  function addLine() {
    var l = LINES[k++ % LINES.length];
    var li = document.createElement('li');
    li.innerHTML = '<span class="ic" style="background:' + l[0] + '">' + l[1] + '</span><span>' + l[2] + '<small>' + l[3] + '</small></span>';
    feed.insertBefore(li, feed.firstChild);
    if (window.gsap && !reduce) gsap.from(li, { y: -18, autoAlpha: 0, scale: 0.97, duration: 0.55, ease: 'back.out(1.6)' });
    while (feed.children.length > 6) feed.removeChild(feed.lastChild);
  }
  for (var i = 0; i < 4; i++) addLine();
  if (!reduce) setInterval(addLine, 2600);

  if (!window.gsap || reduce) return;

  // ---------------------------------------------------------------- marquee (ScrollVelocity)
  var rows = Array.prototype.slice.call(document.querySelectorAll('.lp-row'));
  rows.forEach(function (row) {           // duplicate the content so the loop is seamless
    row.innerHTML += row.innerHTML;
    row._x = 0;
    row._dir = parseFloat(row.dataset.speed) || 1;
  });
  var boost = 0;
  if (window.ScrollTrigger) {
    ScrollTrigger.create({ onUpdate: function (self) { boost = Math.min(Math.abs(self.getVelocity()) / 300, 10); } });
  }
  gsap.ticker.add(function (time, dt) {
    boost *= 0.94;
    rows.forEach(function (row) {
      var half = row.scrollWidth / 2;
      row._x += row._dir * (0.04 + 0.05 * boost) * dt;
      if (row._x <= -half) row._x += half;
      if (row._x > 0) row._x -= half;
      row.style.transform = 'translate3d(' + row._x + 'px,0,0)';
    });
  });

  // ---------------------------------------------------------------- how it works
  if (window.ScrollTrigger) {
    gsap.to('#how-bar', { width: '100%', ease: 'none',
      scrollTrigger: { trigger: '.lp-steps', start: 'top 60%', end: 'bottom 70%', scrub: true } });
    gsap.utils.toArray('.lp-steps li').forEach(function (li) {
      gsap.from(li.children, { y: 30, autoAlpha: 0, duration: 0.8, ease: 'expo.out', stagger: 0.08,
        scrollTrigger: { trigger: li, start: 'top 82%', once: true } });
    });
    gsap.from('.lp-get', { y: 30, autoAlpha: 0, duration: 0.9, ease: 'expo.out', stagger: 0.08,
      scrollTrigger: { trigger: '.lp-gets', start: 'top 85%', once: true } });
    gsap.from('.lp-viz.prices i', { width: 0, duration: 1.2, ease: 'expo.out', stagger: 0.1,
      scrollTrigger: { trigger: '.lp-gets', start: 'top 75%', once: true } });
    gsap.from('.lp-place', { y: 26, autoAlpha: 0, duration: 0.8, ease: 'expo.out', stagger: 0.06,
      scrollTrigger: { trigger: '.lp-where', start: 'top 85%', once: true } });
  }
})();
