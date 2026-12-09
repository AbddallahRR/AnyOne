import logging
from queue import Full

from fastapi import HTTPException

from core.database import (
    get_conn,
    get_content_ref,
    get_watched_chapters,
    queue_dismiss_completed,
    queue_find_active,
    queue_get_status,
    queue_insert,
    save_content_to_db,
)
from core.download_progress import get as get_file_progress
from core.download_worker import download_queue
from core.models import (
    DownloadChapterRequest,
    DownloadChaptersRequest,
    DownloadJob,
    DownloadRequest,
    QueueDismissRequest,
)
from core.utils import normalize_title

from . import api_router
from .common import _require_source, cover_url_for, local_cover_url

logger = logging.getLogger(__name__)


def _persist_content(data) -> str:
    """Register the content row and return its content_ref. Never fatal."""
    try:
        save_content_to_db(data.type, data.source, data.content_id, data.title, '')
    except Exception as exc:
        logger.warning(f"No se pudo guardar content en BD para {data.content_id}: {exc}")
    return get_content_ref(data.source, data.content_id)


def _enqueue(ref: str, data, chapter_id: str | None = None,
            skip_existing: bool = False, **extra) -> int | None:
    """Insert a queue row and hand the job to the workers.

    Returns the job id, or None when it was already queued and
    *skip_existing* is set.
    """
    existing = queue_find_active(ref, chapter_id)
    if existing:
        if skip_existing:
            return None
        raise HTTPException(
            status_code=409, detail=f"Ya está en cola (estado: {existing['status']})"
        )
    job_id = queue_insert(ref, data.type, data.title, chapter_id)
    try:
        download_queue.put(DownloadJob(
            id=job_id,
            content_ref=ref,
            type=data.type,
            title=data.title,
            chapter_id=chapter_id,
            **extra,
        ), timeout=5)
    except Full:
        raise HTTPException(status_code=503, detail='Cola de descarga llena, intente más tarde')
    return job_id


@api_router.get('/queue/status')
def api_queue_status():
    active, pending, completed = queue_get_status()
    # local_id identifica la carpeta en disco: permite agrupar descargas y
    # notificaciones de la misma serie en una sola tarjeta.
    for job in (*active, *pending, *completed):
        job['cover'] = _resolve_job_cover(job)
        job['local_id'] = normalize_title(job['title'])
    for job in (*active, *pending):
        fp = get_file_progress(job['id'])
        if fp:
            job['file_progress'] = fp
    # Un capítulo ya visto deja de ser actividad pendiente: su chip y, si era
    # el último, la tarjeta entera desaparecen.
    watched_by_series = {}
    visible = []
    for job in completed:
        local = job['local_id']
        if local not in watched_by_series:
            watched_by_series[local] = set(get_watched_chapters(f'local:{local}'))
        if str(job['chapter_number']) not in watched_by_series[local]:
            visible.append(job)
    return {'active': active, 'queue': pending, 'completed': visible}


@api_router.post('/queue/dismiss')
def api_dismiss_completed(data: QueueDismissRequest):
    queue_dismiss_completed(data.content_ref)
    return {'ok': True}


def _resolve_job_cover(job) -> str | None:
    """Portada de un job de cola: BD (contenido remoto) o disco (serie local)."""
    ref = job['content_ref']
    ctype = job['type']
    title = job['title'] or ''
    row = get_conn().execute('SELECT cover FROM content WHERE id = ?', (ref,)).fetchone()
    cover = row['cover'] if row else None
    if cover:
        return cover_url_for(ctype, title, cover)
    if ref.startswith('local:'):
        return local_cover_url(ctype, ref[6:])
    return None


@api_router.post('/download')
def api_download(data: DownloadRequest):
    _require_source(data.type, data.source)
    ref = _persist_content(data)

    excluded_chapters: list[str] = []
    if data.exclude_watched:
        safe_title = normalize_title(data.title)
        excluded_chapters = list(get_watched_chapters(f"local:{safe_title}"))
        if excluded_chapters:
            logger.debug(f"Excluyendo {len(excluded_chapters)} capítulos vistos para '{data.title}'")

    job_id = _enqueue(ref, data, excluded_chapters=excluded_chapters)
    return {'job_id': job_id, 'message': 'Descarga encolada'}


@api_router.post('/download/chapter')
def api_download_chapter(data: DownloadChapterRequest):
    _require_source(data.type, data.source)
    ref = _persist_content(data)

    job_id = _enqueue(ref, data, data.chapter_id)
    return {'job_id': job_id, 'message': 'Capítulo encolado para descarga'}


@api_router.post('/download/chapters')
def api_download_chapters(data: DownloadChaptersRequest):
    _require_source(data.type, data.source)
    ref = _persist_content(data)

    job_ids = [
        job_id for job_id in (
            _enqueue(ref, data, ch_id, skip_existing=True) for ch_id in data.chapter_ids
        ) if job_id is not None
    ]

    return {
        'job_ids': job_ids,
        'count': len(job_ids),
        'message': f'{len(job_ids)} de {len(data.chapter_ids)} capítulos encolados',
    }
