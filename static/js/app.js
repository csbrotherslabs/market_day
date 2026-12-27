const body = document.body;
const toggle = document.getElementById('themeToggle');
const collapseBtn = document.getElementById('collapseBtn');
const appShell = document.getElementById('appShell');
const profileMenuToggle = document.getElementById('profileMenuToggle');
const profileMenu = document.getElementById('profileMenu');
const profileMenuClose = document.getElementById('profileMenuClose');
const accountDrawerBackdrop = document.getElementById('accountDrawerBackdrop');
const mobileSidebar = document.getElementById('mobileSidebar');
const mobileSidebarClose = document.getElementById('mobileSidebarClose');
const mobileSidebarBackdrop = document.getElementById('mobileSidebarBackdrop');

const readPreference = key => { try { return localStorage.getItem(key); } catch (_) { return null; } };
const writePreference = (key, value) => { try { localStorage.setItem(key, value); } catch (_) {} };
const savedTheme = readPreference('marketflow-theme');
const savedSidebar = readPreference('marketflow-sidebar');

body.classList.toggle('light', savedTheme === 'light' || (!savedTheme && !window.matchMedia('(prefers-color-scheme: dark)').matches));

if (savedSidebar === 'collapsed' && window.innerWidth > 900 && appShell) {
  appShell.classList.add('collapsed');
}

if (toggle) {
  toggle.setAttribute('aria-pressed', String(body.classList.contains('light')));
  toggle.addEventListener('click', () => {
    body.classList.toggle('light');
    toggle.setAttribute('aria-pressed', String(body.classList.contains('light')));
    writePreference('marketflow-theme', body.classList.contains('light') ? 'light' : 'dark');
  });
}

const sidebarMedia = window.matchMedia('(max-width: 900px)');
const accountMedia = window.matchMedia('(max-width: 700px)');
const sidebarOpen = () => mobileSidebar?.classList.contains('mobile-open');
const accountOpen = () => profileMenu && !profileMenu.classList.contains('hidden');

function setBackdrop(backdrop, open) {
  backdrop?.classList.toggle('hidden', !open);
}
function syncSidebar() {
  if (!mobileSidebar) return;
  mobileSidebar.inert = sidebarMedia.matches && !sidebarOpen();
  const location = mobileSidebar.querySelector('.location-chip-sidebar');
  if (location) location.inert = !sidebarMedia.matches && appShell.classList.contains('collapsed');
  collapseBtn?.setAttribute('aria-expanded', String(sidebarMedia.matches ? sidebarOpen() : !appShell.classList.contains('collapsed')));
}
function closeMobileSidebar(restore = true) {
  if (!mobileSidebar) return;
  const wasOpen = sidebarOpen();
  mobileSidebar.classList.remove('mobile-open');
  body.classList.remove('mobile-sidebar-open');
  if (wasOpen && restore) collapseBtn?.focus();
  syncSidebar();
  setBackdrop(mobileSidebarBackdrop, false);
}
function closeProfileMenu(restore = true) {
  if (!profileMenu) return;
  const wasOpen = accountOpen();
  if (wasOpen && restore) profileMenuToggle?.focus();
  profileMenu.classList.add('hidden');
  profileMenu.inert = true;
  profileMenuToggle?.setAttribute('aria-expanded', 'false');
  body.classList.remove('account-drawer-open');
  setBackdrop(accountDrawerBackdrop, false);
}
function openMobileSidebar() {
  closeProfileMenu(false);
  mobileSidebar.classList.add('mobile-open');
  body.classList.add('mobile-sidebar-open');
  syncSidebar();
  setBackdrop(mobileSidebarBackdrop, true);
  mobileSidebarClose?.focus();
}
function openProfileMenu() {
  closeMobileSidebar(false);
  profileMenu.classList.remove('hidden');
  profileMenu.inert = false;
  profileMenuToggle.setAttribute('aria-expanded', 'true');
  body.classList.toggle('account-drawer-open', accountMedia.matches);
  setBackdrop(accountDrawerBackdrop, accountMedia.matches);
  const target = accountMedia.matches ? profileMenuClose : profileMenu.querySelector('a');
  target?.focus();
}
function syncLayout() {
  closeMobileSidebar(false);
  if (appShell) appShell.classList.toggle('collapsed', !sidebarMedia.matches && readPreference('marketflow-sidebar') === 'collapsed');
  syncSidebar();
}
syncLayout();
sidebarMedia.addEventListener('change', syncLayout);
accountMedia.addEventListener('change', () => closeProfileMenu());
collapseBtn?.addEventListener('click', () => {
  if (sidebarMedia.matches) {
    sidebarOpen() ? closeMobileSidebar() : openMobileSidebar();
  } else {
    appShell.classList.toggle('collapsed');
    writePreference('marketflow-sidebar', appShell.classList.contains('collapsed') ? 'collapsed' : 'expanded');
    syncSidebar();
  }
});
mobileSidebarClose?.addEventListener('click', () => closeMobileSidebar());
mobileSidebarBackdrop?.addEventListener('click', () => closeMobileSidebar());
mobileSidebar?.querySelectorAll('a, #openLocationModal').forEach(link => link.addEventListener('click', () => closeMobileSidebar()));
profileMenuToggle?.addEventListener('click', event => {
  event.stopPropagation();
  accountOpen() ? closeProfileMenu() : openProfileMenu();
});
profileMenuClose?.addEventListener('click', () => closeProfileMenu());
accountDrawerBackdrop?.addEventListener('click', () => closeProfileMenu());
document.addEventListener('click', event => {
  if (accountOpen() && !accountMedia.matches && !profileMenu.contains(event.target) && !profileMenuToggle.contains(event.target)) closeProfileMenu(false);
});
document.addEventListener('keydown', event => {
  // Do not intercept the independent location dialog.
  if (document.getElementById('locationModal')?.classList.contains('hidden') === false) return;
  if (event.key === 'Escape') {
    if (accountOpen()) closeProfileMenu();
    else if (sidebarOpen()) closeMobileSidebar();
  }
  const panel = sidebarOpen() ? mobileSidebar : accountOpen() && accountMedia.matches ? profileMenu : null;
  if (event.key !== 'Tab' || !panel) return;
  const items = [...panel.querySelectorAll('a[href], button:not([disabled]), input:not([disabled])')].filter(el => el.getClientRects().length);
  const first = items[0], last = items[items.length - 1];
  if (!first) return;
  if (!panel.contains(document.activeElement) || (!event.shiftKey && document.activeElement === last) || (event.shiftKey && document.activeElement === first)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  }
});

// Store-template selector enhancements: responsive actions + dedicated AI image slots.
if (window.location.pathname.endsWith('/sellers/stores/add/')) {
  const templateImages = {
    fresh_simple: {
      file: '/static/images/store_templates/fresh-simple-hero.webp',
      label: 'Fresh & Simple template image',
      placeholder: 'Fresh produce market hero'
    },
    boutique: {
      file: '/static/images/store_templates/boutique-hero.webp',
      label: 'Boutique template image',
      placeholder: 'African spices and specialty foods'
    },
    story_impact: {
      file: '/static/images/store_templates/story-impact-hero.webp',
      label: 'Story & Impact template image',
      placeholder: 'Local harvest and community story'
    },
    modern_market: {
      file: '/static/images/store_templates/modern-market-hero.webp',
      label: 'Modern Market template image',
      placeholder: 'Modern Ghana market seller'
    },
    premium_showcase: {
      file: '/static/images/store_templates/premium-showcase-hero.webp',
      label: 'Premium Showcase template image',
      placeholder: 'Premium produce harvest still life'
    },
    creative_unique: {
      file: '/static/images/store_templates/creative-unique-hero.webp',
      label: 'Creative & Unique template image',
      placeholder: 'Market sellers and community collage'
    }
  };

  if (!document.getElementById('templateCardActionStyles')) {
    const style = document.createElement('style');
    style.id = 'templateCardActionStyles';
    style.textContent = `
      .template-grid {
        grid-template-columns: repeat(auto-fit, minmax(285px, 1fr)) !important;
        align-items: stretch;
      }
      .template-card {
        height: 100%;
        min-width: 0;
      }
      .template-preview {
        height: 205px !important;
        padding: 0 !important;
        position: relative;
        isolation: isolate;
        background: #eaf3e8 !important;
      }
      .template-preview .preview-nav,
      .template-preview .preview-hero,
      .template-preview .preview-products {
        display: none !important;
      }
      .template-image-slot {
        position: absolute;
        inset: 0;
        overflow: hidden;
        background: linear-gradient(135deg, #e8f4e5, #d6ead1);
      }
      .template-image-slot img {
        width: 100%;
        height: 100%;
        display: block;
        object-fit: cover;
        object-position: center;
      }
      .template-image-slot.is-empty img {
        display: none;
      }
      .template-image-placeholder {
        position: absolute;
        inset: 0;
        display: none;
        align-items: center;
        justify-content: center;
        padding: 24px;
        text-align: center;
        color: #55705b;
        background:
          radial-gradient(circle at 25% 25%, rgba(255,255,255,.8), transparent 30%),
          linear-gradient(135deg, #edf7ea, #d8ead3);
      }
      .template-image-slot.is-empty .template-image-placeholder {
        display: flex;
      }
      .template-image-placeholder-inner {
        max-width: 210px;
      }
      .template-image-placeholder-icon {
        width: 42px;
        height: 42px;
        margin: 0 auto 10px;
        border-radius: 13px;
        display: grid;
        place-items: center;
        background: rgba(15,159,82,.12);
        color: #0b8f48;
        font-size: 20px;
      }
      .template-image-placeholder strong {
        display: block;
        color: #183c24;
        font-size: 13px;
        margin-bottom: 5px;
      }
      .template-image-placeholder small {
        display: block;
        font-size: 10.5px;
        line-height: 1.45;
        opacity: .75;
      }
      .template-image-overlay {
        position: absolute;
        inset: auto 0 0;
        min-height: 62px;
        padding: 22px 14px 11px;
        display: flex;
        align-items: flex-end;
        background: linear-gradient(to top, rgba(4,20,10,.72), transparent);
        color: #fff;
        pointer-events: none;
      }
      .template-image-overlay span {
        font-size: 10px;
        font-weight: 650;
        letter-spacing: .02em;
        opacity: .92;
      }
      .template-title-row {
        align-items: flex-start;
      }
      .template-title-row h3 {
        min-width: 0;
      }
      .template-badge {
        flex: 0 0 auto;
      }
      .template-card-actions {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 8px;
        width: 100%;
        margin-top: auto;
        padding-top: 4px;
        align-items: stretch;
      }
      .template-card-actions.is-narrow {
        grid-template-columns: 1fr;
      }
      .template-card-actions .btn {
        width: 100% !important;
        min-width: 0;
        min-height: 36px;
        height: 36px;
        margin: 0 !important;
        padding: 7px 9px;
        font-size: 11.5px;
        line-height: 1;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .template-card-actions.is-narrow .btn {
        height: 38px;
        white-space: normal;
        overflow: visible;
        text-overflow: clip;
      }
      @media (max-width: 980px) {
        .template-grid {
          grid-template-columns: repeat(2, minmax(260px, 1fr)) !important;
        }
      }
      @media (max-width: 640px) {
        .template-grid {
          grid-template-columns: 1fr !important;
        }
        .template-preview {
          height: 220px !important;
        }
      }
    `;
    document.head.appendChild(style);
  }

  document.querySelectorAll('.template-card').forEach((card) => {
    const selectLink = card.querySelector('a[href^="?template="]');
    if (!selectLink) return;

    const match = selectLink.getAttribute('href').match(/\?template=([^&]+)/);
    if (!match) return;

    const rawTemplateKey = match[1];
    const templateKey = encodeURIComponent(rawTemplateKey);
    const imageConfig = templateImages[rawTemplateKey];
    const preview = card.querySelector('.template-preview');

    if (preview && imageConfig && !preview.querySelector('.template-image-slot')) {
      const slot = document.createElement('div');
      slot.className = 'template-image-slot';

      const image = document.createElement('img');
      image.src = imageConfig.file;
      image.alt = imageConfig.label;
      image.loading = 'lazy';
      image.decoding = 'async';

      const placeholder = document.createElement('div');
      placeholder.className = 'template-image-placeholder';
      placeholder.innerHTML = `
        <div class="template-image-placeholder-inner">
          <div class="template-image-placeholder-icon">▧</div>
          <strong>AI image slot</strong>
          <small>${imageConfig.placeholder}<br>${imageConfig.file.split('/').pop()}</small>
        </div>
      `;

      const overlay = document.createElement('div');
      overlay.className = 'template-image-overlay';
      overlay.innerHTML = `<span>${imageConfig.file.split('/').pop()}</span>`;

      image.addEventListener('error', () => slot.classList.add('is-empty'));
      image.addEventListener('load', () => slot.classList.remove('is-empty'));

      slot.appendChild(image);
      slot.appendChild(placeholder);
      slot.appendChild(overlay);
      preview.appendChild(slot);
    }

    if (!card.querySelector('.template-preview-action')) {
      const actions = document.createElement('div');
      actions.className = 'template-card-actions';

      const previewLink = document.createElement('a');
      previewLink.className = 'btn btn-outline btn-sm template-preview-action';
      previewLink.href = `/sellers/stores/templates/${templateKey}/preview/`;
      previewLink.target = '_blank';
      previewLink.rel = 'noopener';
      previewLink.textContent = 'Preview Template';

      selectLink.classList.add('btn-sm');
      actions.appendChild(previewLink);
      actions.appendChild(selectLink);
      card.appendChild(actions);
    }

    const actions = card.querySelector('.template-card-actions');
    if (!actions) return;

    const syncCardActions = () => {
      actions.classList.toggle('is-narrow', card.getBoundingClientRect().width < 350);
    };

    syncCardActions();

    if ('ResizeObserver' in window) {
      const observer = new ResizeObserver(syncCardActions);
      observer.observe(card);
    } else {
      window.addEventListener('resize', syncCardActions);
    }
  });
}


// Add marketplace products to the session cart without reloading the page.
document.addEventListener('submit', async (event) => {
  const form = event.target.closest('.md-cart-form');
  if (!form) return;
  event.preventDefault();

  const button = form.querySelector('.md-cart-button');
  if (!button || button.disabled) return;
  const original = button.innerHTML;
  button.disabled = true;
  button.classList.add('is-adding');
  button.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i><span>Adding...</span>';

  try {
    const response = await fetch(form.action, {
      method: 'POST',
      body: new FormData(form),
      headers: {'X-Requested-With': 'XMLHttpRequest'},
      credentials: 'same-origin'
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || 'Unable to add product');

    const count = document.getElementById('navbarCartCount');
    if (count) {
      count.textContent = data.cart_count;
      count.classList.remove('hidden');
      count.classList.remove('cart-count-pop');
      void count.offsetWidth;
      count.classList.add('cart-count-pop');
    }

    button.classList.remove('is-adding');
    button.classList.add('is-added');
    button.innerHTML = '<i class="fa-solid fa-check"></i><span>Added to cart</span>';
    window.setTimeout(() => {
      button.classList.remove('is-added');
      button.innerHTML = original;
      button.disabled = false;
    }, 1300);
  } catch (error) {
    button.classList.remove('is-adding');
    button.classList.add('is-error');
    button.textContent = error.message || 'Try again';
    window.setTimeout(() => {
      button.classList.remove('is-error');
      button.innerHTML = original;
      button.disabled = false;
    }, 1600);
  }
});


