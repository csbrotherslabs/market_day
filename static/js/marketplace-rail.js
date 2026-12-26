document.querySelectorAll('.md-animated-rail').forEach(rail => {
  const section = rail.closest('section');
  const toggle = section.querySelector('[data-rail-toggle]');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  let paused = reduced.matches || document.documentElement.classList.contains("md-lite"), hovering = false;
  function move(direction) {
    const max = rail.scrollWidth - rail.clientWidth;
    if (max <= 1) return;
    const step = (rail.firstElementChild?.getBoundingClientRect().width || 200) + 14;
    const target = direction > 0 && rail.scrollLeft >= max - 2 ? 0 : direction < 0 && rail.scrollLeft <= 2 ? max : rail.scrollLeft + direction * step;
    rail.scrollTo({left: target, behavior: reduced.matches ? 'instant' : 'smooth'});
  }
  function label() { toggle.textContent = paused ? 'Play' : 'Pause'; toggle.setAttribute('aria-label', paused ? 'Start automatic scrolling' : 'Pause automatic scrolling'); }
  label();
  toggle.addEventListener('click', () => { paused = !paused; label(); });
  section.querySelector('[data-rail-prev]').addEventListener('click', () => { paused = true; label(); move(-1); });
  section.querySelector('[data-rail-next]').addEventListener('click', () => { paused = true; label(); move(1); });
  section.addEventListener('mouseenter', () => hovering = true);
  section.addEventListener('mouseleave', () => hovering = false);
  rail.addEventListener('pointerdown', () => { paused = true; label(); });
  reduced.addEventListener('change', () => { if (reduced.matches) { paused = true; label(); } });
  document.addEventListener("md-lite", () => { paused = true; label(); });
  let visible = true;
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; }).observe(rail);
  }
  setInterval(() => { if (visible && !paused && !hovering && !document.hidden && !section.contains(document.activeElement)) move(1); }, 4500);
});
