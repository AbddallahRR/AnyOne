// static/js/vue-library-panel.js
// Petite-Vue implementation for the library panel
// No build step required - loads via script tag in base.html

// Ensure Petite-Vue is available (add to base.html if not present)
if (typeof Vue === 'undefined') {
  console.warn('Petite-Vue not loaded. Add <script src="https://unpkg.com/petite-vue@0.4.1/dist/petite-vue.iife.js"></script> to base.html')
}

const LibraryPanel = {
  template: `
    <div class="library-panel-vue">
      <!-- Header -->
      <div class="lib-header">
        <div>
          <h1 class="lib-title">Biblioteca</h1>
          <p class="lib-subtitle">Series descargadas en tu disco</p>
        </div>
        <span class="lib-count">{{ filtered.length }} serie{{ filtered.length !== 1 ? 's' : '' }}</span>
      </div>

      <!-- Search + filters -->
      <div class="lib-controls">
        <div class="lib-search-wrap">
          <i class="fas fa-search lib-search-icon"></i>
          <input type="text" v-model="query" placeholder="Filtrar series…" class="input-field lib-search-input">
        </div>

        <div class="lib-filter-group">
          <button class="lib-filter" :class="{ active: statusFilter === 'all' }" @click="statusFilter = 'all'">
            <span class="lf-dot lf-dot--all"></span>Todas
          </button>
          <button class="lib-filter" :class="{ active: statusFilter === 'watching' }" @click="statusFilter = 'watching'">
            <span class="lf-dot lf-dot--watching"></span>Mirando
          </button>
          <button class="lib-filter" :class="{ active: statusFilter === 'completed' }" @click="statusFilter = 'completed'">
            <span class="lf-dot lf-dot--completed"></span>Visto
          </button>
          <button class="lib-filter" :class="{ active: statusFilter === 'pending' }" @click="statusFilter = 'pending'">
            <span class="lf-dot lf-dot--pending"></span>Pendiente
          </button>
          <button class="lib-filter lf-none" :class="{ active: statusFilter === 'none' }" @click="statusFilter = 'none'">Sin etiqueta</button>
        </div>

        <div class="lib-filter-group">
          <button class="lib-filter type-filter" :class="{ active: typeFilter === 'all' }" @click="typeFilter = 'all'">
            <i class="fas fa-layer-group type-filter-icon"></i>Todo
          </button>
          <button class="lib-filter type-filter" :class="{ active: typeFilter === 'anime' }" @click="typeFilter = 'anime'">
            <i class="fas fa-film type-filter-icon"></i>Anime
          </button>
          <button class="lib-filter type-filter" :class="{ active: typeFilter === 'manga' }" @click="typeFilter = 'manga'">
            <i class="fas fa-book-open type-filter-icon"></i>Manga
          </button>
        </div>
      </div>

      <!-- Continue watching -->
      <div class="recent-section" :class="{ hidden: hasFilter || !recent.length }">
        <h2 class="recent-title"><i class="fas fa-clock"></i> Continuar viendo</h2>
        <div class="recent-grid">
          <RecentCard v-for="item in recent" :key="item.id" :item="item" />
        </div>
      </div>

      <!-- Library results -->
      <div class="media-grid">
        <template v-if="filtered.length === 0">
          <div class="empty-state" style="grid-column:1/-1;">
            <i class="fas fa-filter" v-if="hasFilter"></i>
            <i class="fas fa-folder-open" v-else></i>
            <p v-if="hasFilter">Ninguna serie coincide con el filtro.</p>
            <p v-else>Tu biblioteca está vacía. Usa la búsqueda para descargar series.</p>
          </div>
        </template>
        <template v-else>
          <LibraryCard v-for="item in filtered" :key="item.id" :item="item" :status="getStatus(item.id)" @status-click="openStatusPopup" />
        </template>
      </div>

      <!-- Status popup -->
      <StatusPopup v-if="popupOpen" :ref="popupRef" :options="statusOptions" @close="closePopup" @select="changeStatus" />
      
      <!-- Watching schedule popup -->
      <SchedulePopup v-if="scheduleOpen" :item="scheduleItem" :anchor-el="scheduleClickEvent" @close="closeSchedulePopup" @save="saveSchedule" />
    </div>
  `,
  setup() {
    const { ref, computed, onMounted, onUnmounted } = Vue

    // Reactive state
    const items = ref([])
    const statuses = ref({})
    const recent = ref([])
    const statusFilter = ref('all')
    const typeFilter = ref('all')
    const query = ref('')
    const renderedCards = ref(new Map())

    // Popup state
    const popupOpen = ref(false)
    const popupRef = ref(null)
    const popupTargetRef = ref(null)
    const scheduleOpen = ref(false)
    const scheduleItem = ref(null)
    const scheduleClickEvent = ref(null)

    const STATUS_META = {
      watching:  { label: 'Mirando',   color: 'var(--accent)',  border: 'rgba(196,107,255,0.4)', bg: 'rgba(196,107,255,0.12)', icon: 'fa-eye' },
      completed: { label: 'Visto',     color: '#4ade80',        border: 'rgba(74,222,128,0.4)',  bg: 'rgba(74,222,128,0.12)',  icon: 'fa-check-circle' },
      pending:   { label: 'Pendiente', color: '#fbbf24',        border: 'rgba(251,191,36,0.4)',  bg: 'rgba(251,191,36,0.12)', icon: 'fa-clock' },
      none:      { label: '',          color: '',               border: '',                      bg: '',                      icon: '' },
    }

    const STATUS_ORDER = { watching: 0, pending: 1, completed: 2, none: 3 }

    const statusOptions = ref([
      { value: 'watching',  label: 'Mirando',      icon: 'fa-eye',          color: 'var(--accent)', border: 'rgba(196,107,255,0.35)', bg: 'rgba(196,107,255,0.1)' },
      { value: 'completed', label: 'Visto',         icon: 'fa-check-circle', color: '#4ade80',       border: 'rgba(74,222,128,0.35)',  bg: 'rgba(74,222,128,0.1)'  },
      { value: 'pending',   label: 'Pendiente',     icon: 'fa-clock',        color: '#fbbf24',       border: 'rgba(251,191,36,0.35)', bg: 'rgba(251,191,36,0.1)'  },
      { value: 'none',      label: 'Sin etiqueta',  icon: 'fa-tag',          color: 'var(--muted)',  border: 'var(--border)',         bg: 'transparent'           },
    ])

    const WATCH_DAYS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']

    // Computed
    const hasFilter = computed(() => statusFilter.value !== 'all' || typeFilter.value !== 'all' || query.value !== '')

    const filtered = computed(() => {
      return items.value
        .filter(item => {
          const status = statuses.value[`local:${item.id}`] || 'none'
          return statusFilter.value === 'all' || status === statusFilter.value
        })
        .filter(item => typeFilter.value === 'all' || item.type === typeFilter.value)
        .filter(item => {
          const q = query.value.toLowerCase()
          return (item.title || '').toLowerCase().includes(q) || (item.id || '').toLowerCase().includes(q)
        })
        .sort((a, b) => {
          const sa = STATUS_ORDER[statuses.value[`local:${a.id}`] || 'none']
          const sb = STATUS_ORDER[statuses.value[`local:${b.id}`] || 'none']
          return sa !== sb ? sa - sb : (a.title || '').localeCompare(b.title || '')
        })
    })

    const getStatus = (id) => statuses.value[`local:${id}`] || 'none'

    // Methods
    function openStatusPopup(ref, anchorEl) {
      popupTargetRef.value = ref
      popupRef.value = anchorEl
      popupOpen.value = true
      // Store anchor for schedule popup positioning
      scheduleClickEvent.value = anchorEl
    }

    function closePopup() {
      popupOpen.value = false
      popupTargetRef.value = null
      popupRef.value = null
    }

    async function changeStatus(newStatus) {
      const ref = popupTargetRef.value
      if (!ref) return

      const current = statuses.value[ref] || 'none'
      if (newStatus === current) { closePopup(); return }

      try {
        await window.api.post('/api/library/status', { content_ref: ref, status: newStatus })
        statuses.value = { ...statuses.value, [ref]: newStatus }

        if (newStatus === 'watching') {
          closePopup()
          openSchedulePopup(ref)
          return
        }

        window.showNotification?.(
          newStatus === 'none' ? 'Etiqueta eliminada' : `Marcado como ${STATUS_META[newStatus].label}`,
          'success', 2000
        )
      } catch (err) {
        window.showNotification?.(`Error: ${err.message}`, 'error')
      }
      closePopup()
    }

    function openSchedulePopup(ref) {
      const item = items.value.find(i => `local:${i.id}` === ref) || {}
      scheduleItem.value = { ref, item }
      scheduleOpen.value = true
    }

    function closeSchedulePopup() {
      scheduleOpen.value = false
      scheduleItem.value = null
    }

    async function saveSchedule(day) {
      const { ref, item } = scheduleItem.value
      if (isNaN(day)) { window.showNotification?.('Elige un día', 'info'); return }

      try {
        await window.api.post('/api/schedule', { content_ref: ref, day_of_week: day })
        closeSchedulePopup()
        window.showNotification?.(`${WATCH_DAYS[day]} — se avisará de capítulos nuevos`, 'success', 3000)
      } catch (err) {
        window.showNotification?.(`Error al guardar horario: ${err.message}`, 'error')
      }
    }

    // Real-time updates
    let unwatch = null
    onMounted(() => {
      if (window.Realtime) {
        unwatch = window.Realtime.on('new_chapters', () => {
          refreshLibrary()
        })
      }
      window.addEventListener('anyone:downloads-complete', refreshLibrary)
    })

    onUnmounted(() => {
      if (unwatch) unwatch()
      window.removeEventListener('anyone:downloads-complete', refreshLibrary)
    })

    async function refreshLibrary() {
      try {
        const [libData, statusData] = await Promise.all([
          window.api.get('/api/library'),
          window.api.get('/api/library/status').catch(() => ({})),
        ])
        items.value = libData.items
        statuses.value = statusData
        recent.value = libData.recent || []
        // Animate cards after Vue updates DOM
        Vue.nextTick(() => {
          if (window.animateCards) window.animateCards('#library-panel .media-grid');
        })
      } catch (_) { /* silent */ }
    }

    // Expose for external access (e.g., from app.js)
    return {
      items, statuses, recent,
      statusFilter, typeFilter, query,
      filtered, hasFilter, getStatus,
      STATUS_META, WATCH_DAYS,
      popupOpen, popupRef, popupTargetRef,
      scheduleOpen, scheduleItem, scheduleClickEvent,
      statusOptions,
      openStatusPopup, closePopup, changeStatus,
      openSchedulePopup, closeSchedulePopup, saveSchedule,
      refreshLibrary,
    }
  }
}

// Child components
const LibraryCard = {
  props: ['item', 'status'],
  template: `
    <div class="media-card-wrapper" ref="wrapper">
      <div class="media-card"
        :data-id="item.id"
        :data-title="item.title"
        :data-source="'local'"
        :data-type="item.type"
        :data-cover="item.cover || ''"
        @click="onCardClick">
        <!-- Image area -->
        <div class="card-image">
          <img class="cover-lazy"
            :src="placeholder"
            :data-src="item.cover"
            :alt="item.title"
            style="background:var(--surface);">
          <span class="chip" :class="chipClass">{{ typeLabel }}</span>
          <span class="chip chip-sm" :class="statusChipClass" v-if="statusMeta.label">
            <i :class="['fas', statusMeta.icon]"></i>{{ statusMeta.label }}
          </span>
        </div>
        <!-- Text area -->
        <div class="card-body">
          <p class="card-title">{{ item.title }}</p>
          <div class="card-actions-row">
            <button class="resume-btn" @click.stop="onResume">
              <i class="fas fa-play" style="font-size:9px;"></i> Cap. {{ resumeChapter }}/{{ item.last_chapter || '?' }}
            </button>
            <button class="status-tag-btn" @click.stop="onStatusClick" 
              :style="statusBtnStyle"
              title="Cambiar etiqueta">
              <i class="fas" :class="statusMeta.icon || 'fa-tag'"></i>
            </button>
          </div>
        </div>
      </div>
    </div>
  `,
  setup(props, { emit }) {
    const { ref, computed, onMounted } = Vue
    const wrapper = ref(null)

    const STATUS_META = {
      watching:  { label: 'Mirando',   color: 'var(--accent)',  border: 'rgba(196,107,255,0.4)', bg: 'rgba(196,107,255,0.12)', icon: 'fa-eye' },
      completed: { label: 'Visto',     color: '#4ade80',        border: 'rgba(74,222,128,0.4)',  bg: 'rgba(74,222,128,0.12)',  icon: 'fa-check-circle' },
      pending:   { label: 'Pendiente', color: '#fbbf24',        border: 'rgba(251,191,36,0.4)',  bg: 'rgba(251,191,36,0.12)', icon: 'fa-clock' },
      none:      { label: '',          color: '',               border: '',                      bg: '',                      icon: '' },
    }

    const statusMeta = computed(() => STATUS_META[props.status] || STATUS_META.none)
    const isAnime = computed(() => props.item.type === 'anime')
    const typeLabel = computed(() => isAnime.value ? 'Anime' : 'Manga')
    const chipClass = computed(() => `chip-${isAnime.value ? 'anime' : 'manga'} type-chip`)
    const statusChipClass = computed(() => `chip-${props.status} status-chip`)
    const placeholder = 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" width="2" height="3"%3E%3C/svg%3E'

    const resumeChapter = computed(() => 
      props.item.progress_chapter && props.item.progress_chapter !== '0'
        ? props.item.progress_chapter 
        : (props.item.first_chapter || '1')
    )

    const statusBtnStyle = computed(() => ({
      background: statusMeta.value.bg || 'rgba(255,255,255,0.05)',
      borderColor: statusMeta.value.border || 'var(--border)',
      color: statusMeta.value.color || 'var(--muted)',
    }))

    function onCardClick() {
      if (props.item.type && props.item.id) {
        window.location.href = `/serie/${props.item.type}/local/${props.item.id}`
      }
    }

    function onResume(e) {
      e.stopPropagation()
      if (props.item.type && props.item.id && resumeChapter.value) {
        window.location.href = `/reader/${props.item.type}/local/${props.item.id}/${resumeChapter.value}`
      }
    }

    function onStatusClick(e) {
      e.stopPropagation()
      // Emit event for parent to handle
      emit('status-click', `local:${props.item.id}`, e.currentTarget)
    }

    // Observe lazy images on mount
    onMounted(() => {
      if (window.observeCovers && wrapper.value) {
        window.observeCovers(wrapper.value)
      }
    })

    return {
      wrapper, statusMeta, isAnime, typeLabel, chipClass,
      statusChipClass, placeholder, resumeChapter, statusBtnStyle,
      onCardClick, onResume, onStatusClick,
    }
  }
}

const RecentCard = {
  props: ['item'],
  template: `
    <div class="recent-card" ref="wrapper"
      :data-id="item.id" 
      :data-type="item.type" 
      :data-chapter="item.chapter || '1'"
      @click="onClick">
      <div class="recent-cover-wrap">
        <img class="recent-cover cover-lazy" 
          :data-src="item.cover"
          :src="placeholder"
          :alt="item.title"
          loading="lazy"
          onerror="this.src='data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22120%22 height=%22180%22%3E%3Crect fill=%22%2313131e%22 width=%22120%22 height=%22180%22/%3E%3Ctext x=%2260%22 y=%2290%22 text-anchor=%22middle%22 fill=%22%236e6e88%22 font-size=%2210%22%3ESin portada%3C/text%3E%3C/svg%3E'">
        <span class="chip chip-sm" :class="typeChipClass">{{ typeLabel }}</span>
        <span class="recent-badge"></span>
      </div>
      <div class="recent-info">
        <div class="recent-card-title" :title="item.title">{{ item.title }}</div>
        <div class="recent-meta">{{ metaText }}</div>
        <div class="recent-progress-bar" v-if="chapterTotal > 0">
          <div class="recent-progress-fill" :style="{ width: pct + '%' }"></div>
        </div>
      </div>
    </div>
  `,
  setup(props) {
    const { computed, ref, onMounted } = Vue
    const wrapper = ref(null)

    const isAnime = computed(() => props.item.type === 'anime')
    const typeLabel = computed(() => isAnime.value ? 'Anime' : 'Manga')
    const typeChipClass = computed(() => `chip-${props.item.type} type-chip`)
    const placeholder = 'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22120%22 height=%22180%22%3E%3Crect fill=%22%2313131e%22 width=%22120%22 height=%22180%22/%3E%3C/svg%3E'

    const chapterTotal = computed(() => props.item.chapter_total || 0)
    const progress = computed(() => parseInt(props.item.progress) || 0)
    const total = computed(() => props.item.total_episodes || 0)
    const chapter = computed(() => props.item.chapter || '1')

    const metaText = computed(() => {
      if (isAnime.value) {
        const mins = Math.floor(progress.value / 60)
        const secs = progress.value % 60
        return total.value > 0 
          ? `Cap. ${chapter.value}/${total.value} · ${mins}:${secs.toString().padStart(2, '0')}`
          : `Cap. ${chapter.value} · ${mins}:${secs.toString().padStart(2, '0')}`
      } else {
        const pageInfo = progress.value > 0 ? ` · Pág. ${progress.value}` : ''
        return total.value > 0 
          ? `Cap. ${chapter.value}/${total.value}${pageInfo}`
          : `Cap. ${chapter.value}${pageInfo}`
      }
    })

    const pct = computed(() => {
      if (isAnime.value && chapterTotal.value > 0) {
        return Math.min(Math.round((progress.value / chapterTotal.value) * 100), 100)
      }
      if (!isAnime.value && chapterTotal.value > 1) {
        return Math.min(Math.round((progress.value / (chapterTotal.value - 1)) * 100), 100)
      }
      return 0
    })

    function onClick() {
      if (props.item.type && props.item.id && props.item.chapter) {
        window.location.href = `/reader/${props.item.type}/local/${props.item.id}/${props.item.chapter}`
      }
    }

    onMounted(() => {
      if (window.observeCovers && wrapper.value) {
        window.observeCovers(wrapper.value)
      }
    })

    return { wrapper, isAnime, typeLabel, typeChipClass, placeholder, chapterTotal, metaText, pct, onClick }
  }
}

const StatusPopup = {
  props: ['ref', 'options'],
  emits: ['close', 'select'],
  template: `
    <div id="status-popup" ref="popup" class="status-popup" @click.stop>
      <button v-for="opt in options" :key="opt.value" class="status-option"
        :class="{ active: opt.value === currentStatus, hovered: hoverKey === opt.value }"
        :style="optionStyle(opt)"
        @mouseenter="hoverKey = opt.value"
        @mouseleave="hoverKey = null"
        @click="select(opt.value)">
        <i class="fas" :class="opt.icon" style="font-size:11px; width:14px; text-align:center; flex-shrink:0;"></i>
        <span>{{ opt.label }}</span>
        <i class="fas fa-check" v-if="opt.value === currentStatus" style="margin-left:auto; font-size:10px; opacity:0.7;"></i>
      </button>
    </div>
  `,
  setup(props, { emit }) {
    const { ref, computed, onMounted, onUnmounted, nextTick } = Vue
    const popup = ref(null)
    const hoverKey = ref(null)

    const currentStatus = computed(() => {
      const statuses = window.VueLibraryPanel?.statuses || {}
      return statuses[props.ref] || 'none'
    })

    function optionStyle(opt) {
      const isActive = opt.value === currentStatus.value
      const isHovered = hoverKey.value === opt.value
      const bg = isActive ? opt.bg : (isHovered ? (opt.bg || 'rgba(255,255,255,0.05)') : 'transparent')
      const color = isActive ? opt.color : (isHovered ? (opt.color || 'var(--text)') : 'var(--muted)')
      const border = isActive ? `1px solid ${opt.border}` : '1px solid transparent'
      return {
        display: 'flex',
        alignItems: 'center',
        gap: '9px',
        padding: '7px 10px',
        borderRadius: '8px',
        border,
        background: bg,
        color,
        fontSize: '13px',
        fontFamily: 'var(--ff-body)',
        cursor: 'pointer',
        textAlign: 'left',
        width: '100%',
        transition: 'background 0.12s, color 0.12s',
      }
    }

    function select(value) {
      emit('select', value)
    }

    // Position and animate
    onMounted(async () => {
      await nextTick()
      if (!popup.value || !window.VueLibraryPanel?.popupRef) return

      const anchor = window.VueLibraryPanel.popupRef
      const rect = anchor.getBoundingClientRect()
      const pw = 160, ph = 4 * 38
      let top = rect.bottom + 6
      let left = rect.left
      if (left + pw > window.innerWidth - 8) left = window.innerWidth - pw - 8
      if (top + ph > window.innerHeight - 8) top = rect.top - ph - 6
      if (left < 8) left = 8

      popup.value.style.top = `${top}px`
      popup.value.style.left = `${left}px`

      // Animate in
      await nextTick()
      popup.value.style.opacity = '1'
      popup.value.style.transform = 'scale(1) translateY(0)'

      // Close handlers
      const closeHandler = e => {
        if (!popup.value.contains(e.target) && e.target !== anchor) emit('close')
      }
      const escHandler = e => { if (e.key === 'Escape') emit('close') }
      setTimeout(() => {
        document.addEventListener('click', closeHandler)
        document.addEventListener('keydown', escHandler)
      }, 0)

      // Store cleanup
      popup.value._closeHandler = closeHandler
      popup.value._escHandler = escHandler
    })

    onUnmounted(() => {
      if (popup.value) {
        document.removeEventListener('click', popup.value._closeHandler)
        document.removeEventListener('keydown', popup.value._escHandler)
      }
    })

    return { popup, currentStatus, optionStyle, hoverKey, select }
  }
}

const SchedulePopup = {
  props: ['item', 'anchorEl'],
  emits: ['close', 'save'],
  template: `
    <div id="status-popup" ref="popup" class="status-popup schedule-popup" @click.stop>
      <div style="font-size:12px; color:var(--muted); line-height:1.4;">
        <span style="color:var(--accent); font-weight:600;">Mirando</span> — ¿qué día se chequea {{ item?.item?.title || 'esta serie' }}?
      </div>
      <div style="display:flex; gap:8px;">
        <select ref="daySelect" class="input-field" style="flex:1;">
          <option value="">-- Día --</option>
          <option v-for="(d, i) in WATCH_DAYS" :key="i" :value="i">{{ d }}</option>
        </select>
      </div>
      <div style="display:flex; justify-content:flex-end; gap:8px;">
        <button class="btn-ghost" @click="$emit('close')">Cancelar</button>
        <button class="btn-primary" @click="onSave">Guardar</button>
      </div>
    </div>
  `,
  setup(props, { emit }) {
    const { ref, onMounted, onUnmounted, nextTick } = Vue
    const popup = ref(null)
    const daySelect = ref(null)

    const WATCH_DAYS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']

    function onSave() {
      const day = parseInt(daySelect.value?.value, 10)
      emit('save', day)
    }

    onMounted(async () => {
      await nextTick()
      if (!popup.value || !props.anchorEl) return

      // Position near anchor element
      const anchorEl = props.anchorEl
      const rect = anchorEl.getBoundingClientRect()
      const pw = 250, ph = 170
      let top = rect.bottom + 6
      let left = rect.left
      if (left + pw > window.innerWidth - 8) left = window.innerWidth - pw - 8
      if (top + ph > window.innerHeight - 8) top = rect.top - ph - 6
      if (left < 8) left = 8
      if (top < 8) top = 8

      popup.value.style.top = `${top}px`
      popup.value.style.left = `${left}px`

      await nextTick()
      popup.value.style.opacity = '1'
      popup.value.style.transform = 'scale(1) translateY(0)'

      daySelect.value?.focus()

      const closeHandler = e => { if (!popup.value.contains(e.target)) emit('close') }
      const escHandler = e => { if (e.key === 'Escape') emit('close') }
      setTimeout(() => {
        document.addEventListener('click', closeHandler)
        document.addEventListener('keydown', escHandler)
      }, 0)

      popup.value._closeHandler = closeHandler
      popup.value._escHandler = escHandler
    })

    onUnmounted(() => {
      if (popup.value) {
        document.removeEventListener('click', popup.value._closeHandler)
        document.removeEventListener('keydown', popup.value._escHandler)
      }
    })

    return { popup, daySelect, WATCH_DAYS, onSave }
  }
}

// Export for manual mounting
window.LibraryPanel = LibraryPanel
window.LibraryCard = LibraryCard
window.RecentCard = RecentCard
window.StatusPopup = StatusPopup
window.SchedulePopup = SchedulePopup// cache-bust dom 06 dic 2026 11:57:53 CST
