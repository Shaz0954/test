/* Lead tracking: counts real enquiries only (WhatsApp tap, call tap, sent form). */
(function () {
  var TIKTOK = 'D0VHV5JC77U6QLVQBOTG', last = {};
  function allowed() {
    try { return window.Shopify && Shopify.customerPrivacy && Shopify.customerPrivacy.marketingAllowed(); } catch (e) { return false; }
  }
  /* The TikTok app pixel is sandboxed, so load TikTok here, only on a lead and only with consent. No PageView, so nothing double counts. */
  function tiktok(method) {
    if (!allowed()) return;
    if (!window.ttq) {
      var q = window.ttq = []; window.TiktokAnalyticsObject = 'ttq';
      q.methods = ['page', 'track', 'identify', 'instances', 'debug', 'on', 'off', 'once', 'ready', 'alias', 'group', 'enableCookie', 'disableCookie'];
      q.setAndDefer = function (t, m) { t[m] = function () { t.push([m].concat([].slice.call(arguments, 0))); }; };
      q.methods.forEach(function (m) { q.setAndDefer(q, m); });
      var u = 'https://analytics.tiktok.com/i18n/pixel/events.js';
      q._i = {}; q._i[TIKTOK] = []; q._i[TIKTOK]._u = u; q._t = {}; q._t[TIKTOK] = +new Date(); q._o = {};
      var s = document.createElement('script'); s.async = true; s.src = u + '?sdkid=' + TIKTOK + '&lib=ttq'; document.head.appendChild(s);
    }
    window.ttq.track(method === 'quote_form' ? 'SubmitForm' : 'Contact', { description: method });
  }
  function lead(method) {
    var now = Date.now(); if (last[method] && now - last[method] < 3000) return; last[method] = now;
    try { Shopify.analytics.publish('gam_lead', { method: method, page: location.pathname }); } catch (e) {}
    try { if (window.gtag) gtag('event', 'generate_lead', { method: method }); } catch (e) {}
    try { if (window.fbq && allowed()) fbq('track', method === 'quote_form' ? 'Lead' : 'Contact', { method: method }); } catch (e) {}
    try { tiktok(method); } catch (e) {}
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a'); if (!a) return;
    var h = a.getAttribute('href') || '';
    if (/wa\.me|api\.whatsapp/i.test(h)) lead('whatsapp'); else if (h.indexOf('tel:') === 0) lead('call');
  }, true);
  window.addEventListener('gam:lead', function (e) { lead((e.detail && e.detail.method) || 'quote_form'); });

  /* Hero: one video only, picked for the screen, after the page has loaded. */
  function hero() {
    var c = navigator.connection || {};
    if (c.saveData || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    var v = document.querySelector('video[data-gam-hero]'); if (!v) return;
    v.src = matchMedia('(min-width: 750px)').matches ? v.dataset.desktop : v.dataset.mobile;
    v.muted = true; var p = v.play(); if (p) p.catch(function () {});
  }
  if (document.readyState === 'complete') hero(); else window.addEventListener('load', hero);

  /* Wheel pages: open or close the full builder. */
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-gam-spec]'); if (!b) return;
    var box = document.querySelector('.product__info-container'), closed = box.classList.toggle('gam-spec-closed');
    b.setAttribute('aria-expanded', String(!closed)); b.textContent = closed ? b.dataset.open : b.dataset.close;
  });
})();
