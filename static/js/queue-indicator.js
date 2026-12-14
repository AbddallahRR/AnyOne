// static/js/queue-indicator.js
(function () {
  if (window.location.pathname.startsWith('/reader/')) return;

  // Estilos en queue-indicator.css (cargado desde base.html)

  // ── Posicionar bajo el nav ─────────────────────────────────────────────
  function positionUnderNav() {
    const nav = document.querySelector('.app-nav') || document.querySelector('nav');
    if (!nav) return;
    const navBottom = nav.getBoundingClientRect().bottom;
    const offset = navBottom + 10;
    document.documentElement.style.setProperty('--qi-top', offset + 'px');
  }

  positionUnderNav();

  // Re-calcular si el nav cambia de altura (responsive wrap)
  if (window.ResizeObserver) {
    const nav = document.querySelector('.app-nav') || document.querySelector('nav');
    if (nav) new ResizeObserver(positionUnderNav).observe(nav);
  }

  // ── Crear indicador ────────────────────────────────────────────────────
  let indicator = document.getElementById('qi-indicator');
  if (!indicator) {
    indicator = document.createElement('div');
    indicator.id = 'qi-indicator';
    indicator.innerHTML = `
      <i class="fas fa-arrow-down"></i>
      <span id="qi-label">Descargando…</span>
      <span id="qi-count" style="display:none;"></span>`;
    document.body.appendChild(indicator);
  }

  // ── Panel unificado (vive en _sidebar.html) ────────────────────────────
  const panel      = document.getElementById('activity-panel');
  const panelInner = panel ? panel.querySelector('.activity-panel-inner') : null;

  // Un único control de Actividad (sidebar desktop + bottom-nav móvil).
  const downloadBtn = document.getElementById('nav-activity');
  const activityToggles = [downloadBtn, ...document.querySelectorAll('[data-activity-toggle]')].filter(Boolean);
  const useButton   = activityToggles.length > 0;

  // Badge único: descargas en curso/cola + series con capítulos nuevos.
  let _badgeCounts = { downloads: 0, updates: 0 };
  function renderButtonBadge() {
    const n = _badgeCounts.downloads + _badgeCounts.updates;
    activityToggles.forEach(btn => {
      let b = btn.querySelector('.dl-badge');
      if (n > 0) {
        if (!b) { b = document.createElement('span'); b.className = 'dl-badge'; btn.appendChild(b); }
        b.textContent = n > 99 ? '99+' : n;
      } else if (b) {
        b.remove();
      }
    });
  }
  function updateButtonBadge(downloads) {
    _badgeCounts.downloads = downloads;
    renderButtonBadge();
  }
  window.setActivityUpdatesBadge = (updates) => {
    _badgeCounts.updates = updates || 0;
    renderButtonBadge();
  };

  // ── BroadcastChannel (compartir polling entre pestañas) ────────────────
  let _bc = null;
  try {
    _bc = new BroadcastChannel('anyone:queue');
    _bc.onmessage = (ev) => {
      if (ev.data?.type === 'queue') {
        const hasActivity = _applyQueueData(ev.data.data);
        forceUntil = Date.now() + 5000;
        handleQueueSnapshot(hasActivity);
        scheduleNext(3000);
      } else if (ev.data?.type === 'complete') {
        window.dispatchEvent(new CustomEvent('anyone:downloads-complete'));
      }
    };
  } catch (_) { /* BroadcastChannel no soportado */ }

  // ── Estado ─────────────────────────────────────────────────────────────
  let pollingTimer     = null;
  let forceUntil       = 0;
  let popupOpen        = false;
  let hadActivity      = false;
  let _lastListSignature = null;
  let _queueKeys       = new Set();

  // ── Helpers ────────────────────────────────────────────────────────────
  function showIndicator() {
    if (useButton) return;   // en Inicio el indicador es el badge del botón
    indicator.style.display = 'flex';
    requestAnimationFrame(() => requestAnimationFrame(() => indicator.classList.add('visible')));
  }
  function hideIndicator() {
    if (useButton) return;
    indicator.classList.remove('visible');
    setTimeout(() => { indicator.style.display = 'none'; }, 250);
  }
  function syncToggles(open) {
    activityToggles.forEach(btn => {
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (btn.classList.contains('bn-item')) btn.classList.toggle('active', open);
    });
  }

  function openPanel(section) {
    if (!panel) return;
    popupOpen = true;
    panel.classList.add('open');
    panel.setAttribute('aria-hidden', 'false');
    syncToggles(true);
    // Refresca las notificaciones de capítulos al abrir, sin recargar la página.
    window.Notifications?.refresh();
    const target = document.getElementById(
      section === 'notifications' ? 'updates-section' : 'qi-list'
    );
    target?.scrollIntoView({ block: 'nearest' });
  }
  function closePanel() {
    if (!panel) return;
    popupOpen = false;
    panel.classList.remove('open');
    panel.setAttribute('aria-hidden', 'true');
    syncToggles(false);
  }

  function truncate(str, max = 28) {
    return str && str.length > max ? str.slice(0, max - 1) + '…' : (str || '');
  }

  // Clave común para descargas y notificaciones de la misma serie: la carpeta
  // local (local_id) o, si aún no existe, el content_ref.
  function seriesKey(item) {
    return item.local_id || item.content_ref || item.title || '';
  }

  function groupBySeries(items) {
    const groups = new Map();
    for (const item of items) {
      const key = seriesKey(item);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    }
    return [...groups.values()];
  }

  // Job que representa al grupo: el activo más avanzado o, si no hay
  // activos, el primero de los pendientes/fallidos.
  function pickPrimary(jobs) {
    const active = jobs.filter(j => j.status === 'downloading');
    const rest   = jobs.filter(j => j.status !== 'downloading');
    return active.length
      ? active.reduce((a, b) => ((b.progress || 0) > (a.progress || 0) ? b : a), active[0])
      : rest[0];
  }

  // Progreso vivo de un job: resplandor, indeterminado y texto accesible.
  function getJobProgress(job) {
    const isDownloading = job.status === 'downloading';
    const fp            = job.file_progress || null;
    const singleChapter = !job.total_chapters || job.total_chapters <= 1;
    const pct           = job.progress || 0;
    const cap           = job.current_chapter || 0;
    const total         = job.total_chapters || '?';

    // En descargas de 1 capítulo usa el avance del archivo en curso; en
    // series, el avance por capítulos.
    let glowPct       = pct;
    let indeterminate = false;
    let progressText  = '';
    if (isDownloading) {
      if (singleChapter && fp) {
        indeterminate = !!fp.indeterminate;
        if (!indeterminate) glowPct = fp.percent;
        progressText = `${fp.label || 'Descargando'} ${indeterminate ? '…' : fp.percent + '%'}`;
      } else {
        progressText = `Cap. ${cap}/${total} · ${pct}%`;
      }
    }
    glowPct = Math.max(0, Math.min(100, glowPct || 0));
    return { glowPct, indeterminate, progressText };
  }

  // ── Construir HTML de un job ───────────────────────────────────────────
  function buildJobHtml(job, count = 1) {
    const isDownloading = job.status === 'downloading';
    const isFailed      = job.status === 'failed';
    const { glowPct, indeterminate, progressText } = getJobProgress(job);

    let statusText  = 'En cola';
    let statusClass = 'qi-status-pending';
    if (isFailed) { statusText = 'Error'; statusClass = 'qi-status-failed'; }
    // El badge de "Descargando" sobra: el resplandor ya marca el avance.
    const statusBadge = isDownloading
      ? ''
      : `<span class="qi-job-status ${statusClass}">${statusText}${count > 1 ? ` · ${count}` : ''}</span>`;

    let errorHtml = '';
    if (isFailed && job.error) {
      errorHtml = `<div class="qi-error-text"><i class="fas fa-exclamation-triangle" style="margin-right:5px;"></i>${job.error}</div>`;
    }

    const coverHtml = job.cover
      ? `<img class="cover-thumb" src="${window.imageSrc ? window.imageSrc(job.cover) : job.cover}" alt="" loading="lazy" onerror="this.style.display='none'">`
      : ''

    return `
      <div class="qi-job${isDownloading ? ' qi-job--no-status' : ''}${indeterminate ? ' qi-indeterminate' : ''}" style="--qi-progress:${glowPct}%">
        ${statusBadge}
        <div class="qi-job-main">
          ${coverHtml}
          <div class="qi-job-body">
            <span class="qi-job-title" title="${(job.title || '').replace(/"/g,'&quot;')}">${job.title || '—'}</span>
            <span class="sr-only qi-progress-sr">${progressText}</span>
            ${errorHtml}
          </div>
        </div>
      </div>`;
  }

  // Una tarjeta por serie: el job activo más avanzado representa al grupo y
  // el contador indica cuántos capítulos hay entre manos.
  function buildSeriesHtml(jobs) {
    const primary = pickPrimary(jobs);
    return primary ? buildJobHtml(primary, jobs.length) : '';
  }

  // Descargas de capítulos terminadas: una tarjeta por serie con un chip por
  // capítulo. El chip abre el capítulo local; al quedar visto desaparece.
  function buildCompletedCard(jobs) {
    const job   = jobs[0];
    const local = job.local_id || '';
    const href  = local
      ? `/serie/${job.type}/local/${encodeURIComponent(local)}`
      : '';
    const coverHtml = job.cover
      ? `<img class="cover-thumb" src="${window.imageSrc ? window.imageSrc(job.cover) : job.cover}" alt="" loading="lazy" onerror="this.style.display='none'">`
      : '';

    // Un chip por capítulo, sin duplicados si se descargó dos veces.
    const byNumber = new Map();
    for (const j of jobs) {
      if (j.chapter_number == null || String(j.chapter_number) === '') continue;
      const num = String(j.chapter_number);
      if (!byNumber.has(num)) byNumber.set(num, j);
    }
    const chips = [...byNumber.keys()]
      .sort((a, b) => (parseFloat(a) || 0) - (parseFloat(b) || 0))
      .map(num => `<a class="qi-chapter-chip" href="/reader/${job.type}/local/${encodeURIComponent(local)}/${encodeURIComponent(num)}" title="Ver capítulo ${num}">Cap. ${num}</a>`)
      .join('');
    if (!chips) return '';

    return `<div class="updates-popup-item qi-completed" data-ref="${job.content_ref}" data-local="${local}"${href ? ` data-href="${href}"` : ''}>
      <div class="updates-popup-item-top">
        ${coverHtml}
        <div class="updates-popup-info">
          <span class="updates-popup-title">${job.title || '—'}</span>
        </div>
        <button class="updates-popup-dismiss qi-completed-dismiss" data-ref="${job.content_ref}" title="Eliminar">&times;</button>
      </div>
      <div class="qi-chapter-chips">${chips}</div>
    </div>`;
  }

  // ── Renderizar datos de cola (desde fetch o broadcast) ────────────────
  function _applyQueueData(data) {
    const active    = data.active    || [];
    const pending   = (data.queue    || []).filter(j => j.status === 'pending');
    const failed    = (data.queue    || []).filter(j => j.status === 'failed');
    const completed = data.completed || [];

    // Tarjetas de descargas terminadas visibles en el panel (una por serie,
    // ocultando las que ya tienen una descarga en curso/cola).
    const jobs            = [...active, ...pending, ...failed];
    const groups          = groupBySeries(jobs);
    const activeKeys      = new Set(groups.map(g => seriesKey(g[0])));
    const completedGroups = groupBySeries(completed)
      .filter(g => !activeKeys.has(seriesKey(g[0])));

    const hasActivity = active.length > 0 || pending.length > 0;
    const label       = document.getElementById('qi-label');
    const countBadge  = document.getElementById('qi-count');

    // Badge: trabajos en curso/cola + tarjetas de descargas terminadas sin descartar.
    updateButtonBadge(active.length + pending.length + completedGroups.length);

    if (active.length > 0) {
      const best = active.reduce((a, b) => (a.progress > b.progress ? a : b), active[0]);
      if (label) label.textContent = truncate(best.title);
      if (countBadge) {
        countBadge.style.display = active.length > 1 ? 'inline' : 'none';
        countBadge.textContent   = `+${active.length - 1}`;
      }
      showIndicator();
    } else if (pending.length > 0) {
      if (label) label.textContent = `En cola: ${pending.length}`;
      if (countBadge) countBadge.style.display = 'none';
      showIndicator();
    } else if (failed.length > 0 && Date.now() < forceUntil) {
      if (label) label.textContent = `${failed.length} error${failed.length > 1 ? 'es' : ''}`;
      if (countBadge) countBadge.style.display = 'none';
      showIndicator();
    } else if (!hasActivity && Date.now() >= forceUntil) {
      hideIndicator();
    }

    const listDiv = document.getElementById('qi-list');
    if (listDiv) {
      // Una serie con descarga en curso/cola no repite su tarjeta de
      // descarga terminada ni su notificación de capítulos nuevos.
      const latest = groups.slice(0, 5);

      const completedHtml = completedGroups.map(buildCompletedCard).join('');
      const html = latest.map(buildSeriesHtml).join('') + completedHtml;
      // La firma ignora el progreso vivo (cambia cada poll): el DOM solo se
      // reconstruye cuando cambia la estructura (series, estados, capítulos).
      const signature = JSON.stringify(latest.map(jobs => {
        const p = pickPrimary(jobs);
        return p ? [seriesKey(jobs[0]), jobs.length, p.status, p.title, p.cover, p.error] : null;
      })) + completedHtml;
      if (signature !== _lastListSignature) {
        _lastListSignature = signature;
        listDiv.innerHTML = html;
      }
      // Repintar solo el resplandor y el texto accesible sobre las tarjetas
      // existentes: recrear el DOM cada 2 s redecodifica portadas y reinicia
      // el backdrop-filter, lo que se ve como parpadeo del panel.
      const cards = listDiv.querySelectorAll('.qi-job');
      latest.forEach((jobs, i) => {
        const job = pickPrimary(jobs);
        const el  = cards[i];
        if (!job || !el) return;
        const { glowPct, indeterminate, progressText } = getJobProgress(job);
        el.style.setProperty('--qi-progress', `${glowPct}%`);
        el.classList.toggle('qi-indeterminate', indeterminate);
        const sr = el.querySelector('.qi-progress-sr');
        if (sr) sr.textContent = progressText;
      });

      _queueKeys = new Set([
        ...activeKeys,
        ...completedGroups.map(g => seriesKey(g[0])),
      ]);
    }

    // Las notificaciones de una serie que ya tiene tarjeta en la cola se ocultan.
    window.Notifications?.sync?.();

    return hasActivity;
  }

  // ── Aviso de descarga terminada ────────────────────────────────────────
  function onQueueFinished() {
    window.dispatchEvent(new CustomEvent('anyone:downloads-complete'));
    if (_bc) _bc.postMessage({ type: 'complete' });
  }

  // Detecta la transición cola activa → vacía. Se llama con cada snapshot
  // (fetch propio o broadcast de otra pestaña) sin depender de forceUntil.
  function handleQueueSnapshot(hasActivity) {
    if (hadActivity && !hasActivity) onQueueFinished();
    hadActivity = hasActivity;
  }

  // ── Fetch y render del estado de la cola ──────────────────────────────
  async function fetchQueueStatus() {
    try {
      const data = await api.get('/api/queue/status');
      const hasActivity = _applyQueueData(data);
      if (_bc) _bc.postMessage({ type: 'queue', data });

      handleQueueSnapshot(hasActivity);

      if (hasActivity) {
        forceUntil = Date.now() + 5000;
        scheduleNext(2000);
      } else if (Date.now() < forceUntil) {
        scheduleNext(2000);
      } else {
        // ponytail: poll lento en reposo para ver jobs encolados en segundo
        // plano (auto-descargas del watcher). Si molesta, pasar a SSE
        // CHANNEL_DOWNLOADS (ya existe el endpoint, nadie emite).
        scheduleNext(5000);
      }
    } catch (err) {
      console.error('queue-indicator:', err);
      showNotification('Error al consultar cola de descarga', 'error');
      scheduleNext(5000);
    }
  }

  function scheduleNext(ms) {
    clearPolling();
    pollingTimer = setTimeout(fetchQueueStatus, ms);
  }
  function clearPolling() {
    if (pollingTimer) { clearTimeout(pollingTimer); pollingTimer = null; }
  }

  // ── Eventos ────────────────────────────────────────────────────────────
  function togglePanel(section) {
    if (popupOpen) { closePanel(); return; }
    fetchQueueStatus().then(() => openPanel(section));
  }

  indicator.addEventListener('click', e => { e.stopPropagation(); togglePanel('downloads'); });
  activityToggles.forEach(btn => btn.addEventListener('click', e => { e.stopPropagation(); togglePanel('downloads'); }));

  document.getElementById('activity-close-btn')?.addEventListener('click', closePanel);

  // Descargas terminadas: clic → serie local; × → descartar el aviso.
  document.getElementById('qi-list')?.addEventListener('click', async (e) => {
    if (e.target.closest('.qi-chapter-chip')) return; // el enlace abre el lector
    const item = e.target.closest('.qi-completed');
    if (!item) return;
    if (e.target.closest('.qi-completed-dismiss')) {
      e.stopPropagation();
      item.remove();
      _lastListSignature = null;
      await Promise.all([
        api.post('/api/queue/dismiss', { content_ref: item.dataset.ref }).catch(() => {}),
        // Descarta también el aviso de capítulos nuevos oculto bajo esta tarjeta.
        window.Notifications?.acknowledgeForSeries?.(item.dataset.local),
      ]);
      fetchQueueStatus();
      return;
    }
    if (item.dataset.href) window.location.href = item.dataset.href;
  });

  document.addEventListener('click', e => {
    if (!popupOpen) return;
    if (panelInner && panelInner.contains(e.target)) return;
    if (indicator.contains(e.target)) return;
    if (activityToggles.some(btn => btn.contains(e.target))) return;
    closePanel();
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && popupOpen) closePanel();
  });

  // Los timers se estrangulan en pestañas ocultas: refresca al volver.
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) fetchQueueStatus();
  });

  // ── API pública ────────────────────────────────────────────────────────
  window.showDownloadIndicator = function () {
    forceUntil = Date.now() + 10000;
    showIndicator();
    clearPolling();
    fetchQueueStatus();
  };

  // Abre el panel desde otras partes (campana de notificaciones).
  window.ActivityPanel = {
    open(section) {
      if (popupOpen) { openPanel(section); return; }
      fetchQueueStatus().then(() => openPanel(section));
    },
    close: closePanel,
    isOpen: () => popupOpen,
    queueKeys: () => _queueKeys,
  };

  // ── Arrancar ───────────────────────────────────────────────────────────
  fetchQueueStatus();
})();