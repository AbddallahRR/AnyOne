// static/js/base.js
// Global utilities shared across all pages.

/* ── Body ready (fade-in progresivo; sin JS la página sigue visible) ── */
document.addEventListener('DOMContentLoaded', () => {
  document.body.classList.add('page-ready');
});

/* ── Transición al navegar entre páginas del menú (View Transitions, nativo) ──
   Las tabs del menú principal son en-page salvo "Horario"/"Volver", que son
   enlaces: sin esto el salto entre secciones se ve como un corte seco.
   El cross-fade por defecto del navegador se afina en base.css. Si el
   navegador no soporta la API, el enlace navega normal (no hay fallback que
   mantener). */
if (document.startViewTransition && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href]');
    if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    if (a.target || a.hasAttribute('download')) return;
    const href = a.getAttribute('href');
    if (!href || href.startsWith('#') || new URL(a.href).origin !== location.origin) return;
    e.preventDefault();
    document.startViewTransition(() => { location.href = a.href; });
  });
}

/* ── Modal helpers (globales) ── */
window.openModal = function() {
  const m = document.getElementById('modal');
  if (!m) return;
  m.classList.remove('hidden');
  requestAnimationFrame(() => requestAnimationFrame(() => m.classList.add('open')));
};
window.closeModal = function() {
  const m = document.getElementById('modal');
  if (!m) return;
  m.classList.remove('open');
  setTimeout(() => m.classList.add('hidden'), 250);
};

/* ── Proxy de imágenes con Referer obligatorio ──
   img1mw/img2mw solo sirven la imagen si el Referer es manhwaweb.com. */
window.imageSrc = function(url) {
  if (!url) return url;
  try {
    const u = new URL(url, location.origin);
    if (u.hostname === 'img1mw.xyz' || u.hostname === 'img2mw.xyz') {
      return `/api/image?url=${encodeURIComponent(u.href)}`;
    }
  } catch (_) { /* URL inválida: dejar tal cual */ }
  return url;
};

/* ── Accesos rápidos flotantes (móvil): ocultar al bajar, mostrar al subir ── */
(function () {
  const dock = document.querySelector('.app-sidebar');
  if (!dock) return;
  const mobile = matchMedia('(max-width: 640px)');
  let lastY = window.scrollY;
  let ticking = false;

  function update() {
    ticking = false;
    const y = window.scrollY;
    if (!mobile.matches) {
      dock.classList.remove('dock-hidden');
      lastY = y;
      return;
    }
    const delta = y - lastY;
    if (Math.abs(delta) < 8) return;
    if (delta > 0 && y > 80) dock.classList.add('dock-hidden');
    else if (delta < 0) dock.classList.remove('dock-hidden');
    lastY = y;
  }

  window.addEventListener('scroll', () => {
    if (!ticking) {
      ticking = true;
      requestAnimationFrame(update);
    }
  }, { passive: true });

  mobile.addEventListener('change', () => {
    if (!mobile.matches) dock.classList.remove('dock-hidden');
    lastY = window.scrollY;
  });
})();

/* ── Alto real de la bottom-nav: las hojas móviles terminan encima ── */
(function () {
  const nav = document.getElementById('bottom-nav');
  if (!nav) return;
  const apply = () => document.documentElement.style
    .setProperty('--bottom-nav-h', nav.getBoundingClientRect().height + 'px');
  apply();
  if (window.ResizeObserver) new ResizeObserver(apply).observe(nav);
  else window.addEventListener('resize', apply);
})();

/* ── Animate cards with IntersectionObserver (reuses/disconnects per container) ── */
window.animateCards = function(containerSelector, itemSelector) {
  const container = document.querySelector(containerSelector);
  if (!container) return;
  if (container._cardsObserver) container._cardsObserver.disconnect();
  const items = container.querySelectorAll(itemSelector || '.media-card-wrapper, .chapter-pill');
  const observer = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        entry.target.classList.add('visible');
        observer.unobserve(entry.target);
      }
    });
  }, { threshold: 0.04 });
  items.forEach((el, i) => {
    el.style.transitionDelay = `${Math.min(i * 30, 380)}ms`;
    observer.observe(el);
  });
  container._cardsObserver = observer;
};
