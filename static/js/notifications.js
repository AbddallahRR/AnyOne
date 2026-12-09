// static/js/notifications.js
// Badges de novedades (biblioteca + campana) y sección de notificaciones
// dentro del panel unificado de Actividad.
(function () {
  'use strict';

  const tabLibrary = document.getElementById('tab-library');
  const section    = document.getElementById('updates-section');

  // ── Badge global de novedades ─────────────────────────────────────────
  let _lastUpdatesData = null;
  let _lastHtml        = null;

  async function fetchUpdatesBadge() {
    try {
      const data = await api.get('/api/library/updates');
      const total = data.total || 0;

      const oldBadge = tabLibrary.querySelector('.update-badge-global');
      if (oldBadge) oldBadge.remove();

      _lastUpdatesData = (total > 0) ? data : null;
      _updateBellBadge(total);

      if (total > 0) {
        const badge = document.createElement('span');
        badge.className = 'update-badge-global';
        badge.textContent = total > 99 ? '99+' : total;
        badge.title = `${total} serie${total !== 1 ? 's' : ''} con capítulos nuevos`;
        Object.assign(badge.style, {
          position: 'absolute',
          top: '-5px',
          left: '26px',
          background: 'var(--accent)',
          color: '#fff',
          fontSize: '9px',
          fontWeight: '700',
          borderRadius: '999px',
          padding: '1px 5px',
          lineHeight: '1.5',
          pointerEvents: 'none',
          zIndex: '5',
        });
        tabLibrary.style.position = 'relative';
        tabLibrary.appendChild(badge);
      }
    } catch (err) {
      console.warn('fetchUpdatesBadge:', err);
    }
  }

  function _updateBellBadge(total) {
    const bell = document.getElementById('nav-bell');
    if (!bell) return;
    let b = bell.querySelector('.bell-badge');
    if (total > 0) {
      if (!b) {
        b = document.createElement('span');
        b.className = 'bell-badge';
        Object.assign(b.style, {
          position: 'absolute',
          top: '-3px',
          left: '26px',
          background: 'var(--accent)',
          color: '#fff',
          fontSize: '8px',
          fontWeight: '700',
          borderRadius: '999px',
          minWidth: '14px',
          height: '14px',
          lineHeight: '14px',
          textAlign: 'center',
          padding: '0 3px',
          pointerEvents: 'none',
        });
        bell.style.position = 'relative';
        bell.appendChild(b);
      }
      b.textContent = total > 99 ? '99+' : total;
    } else if (b) {
      b.remove();
    }
  }

  function _seriesKey(s) {
    return s.local_id || s.content_ref || '';
  }

  function _buildItemHtml(s) {
    const chs = Array.isArray(s.new_chapters) ? s.new_chapters : [];
    const chText = chs.length > 0
      ? (chs.length <= 3 ? chs.join(', ') : `${chs.slice(0, 2).join(', ')} y ${chs.length - 2} más`)
      : '';
    const link = (s.content_type && s.local_id)
      ? `/serie/${s.content_type}/local/${encodeURIComponent(s.local_id)}`
      : '';
    const coverHtml = s.cover
      ? `<img class="cover-thumb" src="${window.imageSrc ? window.imageSrc(s.cover) : s.cover}" alt="" loading="lazy" onerror="this.style.display='none'">`
      : '';
    const chsHtml = chText ? `<span class="updates-popup-chs">Cap. ${chText}</span>` : '';
    return `<div class="updates-popup-item" data-ref="${s.content_ref}"${link ? ` data-href="${link}"` : ''}>
      <div class="updates-popup-item-top">
        ${coverHtml}
        <div class="updates-popup-info">
          <span class="updates-popup-title">${s.title}</span>
          ${chsHtml}
        </div>
        <button class="updates-popup-dismiss" data-ref="${s.content_ref}" title="Eliminar">&times;</button>
      </div>
    </div>`;
  }

  function _render() {
    if (!section) return;
    const data   = _lastUpdatesData;
    const series = data ? data.series : [];

    // Una serie que ya tiene tarjeta en la cola (descarga en curso o
    // terminada) no se repite como notificación.
    const hidden  = window.ActivityPanel?.queueKeys?.() || new Set();
    const visible = series.filter(s => !hidden.has(_seriesKey(s)));

    let bodyContent = visible.map(_buildItemHtml).join('');
    if (!bodyContent && hidden.size === 0) {
      bodyContent = '<div class="updates-popup-empty">No hay capítulos nuevos por ahora</div>';
    }
    const footer = visible.length
      ? '<div class="updates-popup-footer"><button class="btn-secondary updates-popup-clear-all"><i class="fas fa-check"></i> Marcar todo leído</button></div>'
      : '';

    const html = `<div class="updates-popup-body">${bodyContent}</div>${footer}`;

    // No reemplazar el DOM si nada cambió: evita el parpadeo al refrescar.
    if (html === _lastHtml) return;
    _lastHtml = html;
    section.innerHTML = html;

    _bind(visible);
  }

  function _bind(series) {
    if (!section) return;

    section.querySelectorAll('.updates-popup-item').forEach(item => {
      item.addEventListener('click', e => {
        if (e.target.closest('.updates-popup-dismiss')) return;
        if (item.dataset.href) window.location.href = item.dataset.href;
      });
    });

    section.querySelectorAll('.updates-popup-dismiss').forEach(btn => {
      btn.addEventListener('click', async e => {
        e.stopPropagation();
        await api.post('/api/library/acknowledge-updates', { content_ref: btn.dataset.ref }).catch(() => {});
        await fetchUpdatesBadge();
        _render();
      });
    });

    section.querySelector('.updates-popup-clear-all')?.addEventListener('click', async () => {
      const refs = (series || []).map(s => s.content_ref);
      await api.post('/api/library/acknowledge-updates', { content_refs: refs }).catch(() => {});
      await fetchUpdatesBadge();
      _render();
    });
  }

  // Buscar actualizaciones vive en la cabecera del panel (icono ↻).
  document.getElementById('activity-refresh-btn')?.addEventListener('click', async (e) => {
    e.stopPropagation();
    const btn = e.currentTarget;
    if (btn.disabled) return;
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner"></i>';
    try {
      const result = await api.post('/api/library/check-all-updates');
      await fetchUpdatesBadge();
      _render();
      const newTotal = _lastUpdatesData ? _lastUpdatesData.total : 0;
      const totalQueued = (result.results || []).reduce((sum, r) => sum + (r.queued || 0), 0);
      if (newTotal > 0) {
        const msg = totalQueued > 0
          ? `${newTotal} serie${newTotal !== 1 ? 's' : ''} con novedades — ${totalQueued} capítulo${totalQueued !== 1 ? 's' : ''} encolado${totalQueued !== 1 ? 's' : ''}`
          : `${newTotal} serie${newTotal !== 1 ? 's' : ''} con capítulos nuevos`;
        showNotification(msg, 'success');
      } else {
        showNotification('No se encontraron actualizaciones', 'info');
      }
    } catch (err) {
      showNotification('Error al buscar actualizaciones', 'error');
    } finally {
      btn.disabled = false;
      btn.innerHTML = '<i class="fas fa-sync-alt"></i>';
    }
  });

  function _open() {
    window.ActivityPanel?.open('notifications');
  }

  // ── Bell button → abrir el panel unificado en Notificaciones ──────────
  document.getElementById('nav-bell')?.addEventListener('click', (e) => {
    e.stopPropagation();
    _open();
  });

  // Expuesto para que app.js refresque el badge al recargar la biblioteca.
  window.Notifications = {
    refresh: async () => { await fetchUpdatesBadge(); _render(); },
    toggle: _open,
    sync: _render,
    // Al descartar la tarjeta de una serie, descarta también los avisos que
    // quedaron ocultos bajo ella.
    acknowledgeForSeries: async (key) => {
      if (!key) return;
      const refs = ((_lastUpdatesData?.series) || [])
        .filter(s => _seriesKey(s) === key)
        .map(s => s.content_ref);
      if (!refs.length) return;
      await api.post('/api/library/acknowledge-updates', { content_refs: refs }).catch(() => {});
      await fetchUpdatesBadge();
      _render();
    },
  };

  // Subscribe to real-time new chapters notifications
  window.Realtime?.on('new_chapters', (data) => {
    fetchUpdatesBadge().then(_render);
    if (window.showNotification) {
      window.showNotification(
        `🆕 ${data.total_new} cap. nuevo${data.total_new !== 1 ? 's' : ''} en ${data.content_ref}`,
        'info'
      );
    }
  });

  fetchUpdatesBadge().then(_render);
})();
