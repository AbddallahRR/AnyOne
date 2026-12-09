"""Smoke tests: the app must import, the router must wire up, and the endpoints
touched by the refactor must answer. No network: TestClient is used without the
context manager, so the lifespan (workers, scheduler, source warming) never runs.
"""

import pytest
from fastapi.testclient import TestClient

from core.database import init_db
from core.settings import settings


@pytest.fixture(scope='module')
def client():
    init_db()
    from app import app
    return TestClient(app)


class TestBasics:
    def test_db_is_not_the_development_one(self):
        assert settings.db_path.is_relative_to(settings.db_dir)

    def test_health(self, client):
        assert client.get('/health').json() == {'status': 'ok'}

    def test_pages_render(self, client):
        pages = (
            '/',
            '/settings',
            '/schedule',
            '/serie/manga/local/Demo',
            '/reader/manga/local/Demo/1',
        )
        for path in pages:
            r = client.get(path)
            assert r.status_code == 200, f'{path} -> {r.status_code}'


class TestReadOnlyEndpoints:
    def test_queue_status(self, client):
        body = client.get('/api/queue/status').json()
        assert set(body) == {'active', 'queue', 'completed'}

    def test_completed_chapters_become_chips_and_hide_when_watched(self, client):
        from core.database import (
            get_conn,
            get_series_with_updates,
            queue_dismiss_completed,
            queue_insert,
            set_series_status,
            set_series_updates,
            update_queue_status,
        )
        from core.utils import normalize_title

        ref = 'test:queue-notif'
        title = 'Demo Serie'
        local = f'local:{normalize_title(title)}'

        first = queue_insert(ref, 'anime', title, chapter_id='ch-1')
        second = queue_insert(ref, 'anime', title, chapter_id='ch-2')
        full = queue_insert(ref, 'anime', title)  # descarga de serie completa
        update_queue_status(first, status='completed', chapter_number='1')
        update_queue_status(second, status='completed', chapter_number='2')
        update_queue_status(full, status='completed')

        set_series_status(local, 'watching')
        set_series_updates(local, ['1', '2'])
        try:
            body = client.get('/api/queue/status').json()
            items = [j for j in body['completed'] if j['content_ref'] == ref]
            # Dos chips de capítulo; la serie completa no deja aviso.
            assert {j['chapter_number'] for j in items} == {'1', '2'}
            assert all(j['local_id'] == normalize_title(title) for j in items)

            # Ver el capítulo 1 quita su chip y su novedad pendiente.
            assert client.post('/api/watched', json={
                'content_ref': local, 'chapter': '1'
            }).json() == {'status': 'ok'}
            body = client.get('/api/queue/status').json()
            items = [j for j in body['completed'] if j['content_ref'] == ref]
            assert [j['chapter_number'] for j in items] == ['2']
            updates = {u['content_ref']: u['new_chapters'] for u in get_series_with_updates()}
            assert updates.get(local) == ['2']

            # Descartar la tarjeta borra las descargas completadas de la serie.
            assert client.post('/api/queue/dismiss', json={'content_ref': ref}).json() == {'ok': True}
            body = client.get('/api/queue/status').json()
            assert not [j for j in body['completed'] if j['content_ref'] == ref]
        finally:
            queue_dismiss_completed(ref)
            conn = get_conn()
            with conn:
                conn.execute('DELETE FROM download_queue WHERE content_ref = ?', (ref,))
                conn.execute('DELETE FROM watched_chapters WHERE content_id = ?', (local,))
                conn.execute('DELETE FROM series_status WHERE content_ref = ?', (local,))

    def test_queue_status_includes_local_id_for_all_jobs(self, client):
        from core.database import get_conn, queue_insert
        from core.utils import normalize_title

        ref = 'test:queue-active'
        job_id = queue_insert(ref, 'manga', 'Demo Activa')
        try:
            body = client.get('/api/queue/status').json()
            job = next(j for j in body['queue'] if j['id'] == job_id)
            assert job['local_id'] == normalize_title('Demo Activa')
        finally:
            with get_conn() as conn:
                conn.execute('DELETE FROM download_queue WHERE id = ?', (job_id,))

    def test_api_library_recent(self, client):
        body = client.get('/api/library/recent').json()
        assert isinstance(body, list)

    def test_recent_remote_endpoint_lists_series(self, client):
        from core.database import save_content_to_db, save_progress
        save_content_to_db('anime', 'jkanime', 'zz-test-remoto', 'ZZ Test Remoto', 'http://cover/1.jpg')
        save_progress('jkanime:zz-test-remoto', '3', '0')
        try:
            body = client.get('/api/recent/remote/anime').json()
            assert any(i['content_id'] == 'zz-test-remoto' and i['chapter'] == '3' for i in body)
        finally:
            conn = __import__('core.database', fromlist=['get_conn']).get_conn()
            with conn:
                conn.execute("DELETE FROM user_progress WHERE content_id = ?", ('jkanime:zz-test-remoto',))
                conn.execute("DELETE FROM content WHERE id = ?", ('jkanime:zz-test-remoto',))

    def test_recent_remote_excludes_local(self, client):
        from core.database import get_conn, save_progress
        save_progress('local:zz-test-local', '1', '0')
        try:
            body = client.get('/api/recent/remote/anime').json()
            assert not any(i['content_id'] == 'zz-test-local' for i in body)
        finally:
            conn = get_conn()
            with conn:
                conn.execute("DELETE FROM user_progress WHERE content_id = ?", ('local:zz-test-local',))

    def test_sources_are_listed(self, client):
        body = client.get('/api/settings/sources').json()
        assert isinstance(body, list)
        assert all({'name', 'type', 'label', 'enabled'} <= set(s) for s in body)

    def test_settings_roundtrip_shape(self, client):
        assert isinstance(client.get('/api/settings').json(), dict)

    def test_openapi_builds(self, client):
        # Catches broken route signatures across every router at once.
        assert '/api/search' in client.get('/openapi.json').json()['paths']


class TestImageProxy:
    def test_rejects_foreign_host(self, client):
        r = client.get('/api/image', params={'url': 'http://127.0.0.1/secret'})
        assert r.status_code == 400

    def test_proxies_manhwaweb_cdn(self, client, monkeypatch):
        import httpx

        class FakeResponse:
            status_code = 200
            content = b'image-bytes'
            headers = {'content-type': 'image/webp'}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, url, headers=None):
                return FakeResponse()

        monkeypatch.setattr(httpx, 'AsyncClient', FakeClient)
        r = client.get('/api/image', params={'url': 'https://img2mw.xyz/cover.webp'})
        assert r.status_code == 200
        assert r.content == b'image-bytes'


class TestNotFoundHandling:
    def test_unknown_source_is_404(self, client):
        r = client.get('/api/search?q=naruto&source=nope&type=manga')
        assert r.status_code == 404

    def test_unknown_route_is_404(self, client):
        assert client.get('/api/definitely-not-a-route').status_code == 404


class TestChapterVideoLookup:
    def _dir_with(self, tmp_path, name):
        (tmp_path / name).write_bytes(b'x')
        return tmp_path

    def test_finds_exact_name(self, tmp_path):
        from routers.api.media import _chapter_video
        d = self._dir_with(tmp_path, 'One Piece_005.mp4')
        assert _chapter_video(d, '005').name == 'One Piece_005.mp4'

    def test_pads_numeric_chapter(self, tmp_path):
        from routers.api.media import _chapter_video
        d = self._dir_with(tmp_path, 'One Piece_005.mp4')
        assert _chapter_video(d, '5').name == 'One Piece_005.mp4'

    def test_falls_back_to_bare_number(self, tmp_path):
        from routers.api.media import _chapter_video
        d = self._dir_with(tmp_path, '005.mp4')
        assert _chapter_video(d, '5').name == '005.mp4'

    def test_returns_none_when_absent(self, tmp_path):
        from routers.api.media import _chapter_video
        assert _chapter_video(tmp_path, '5') is None

    def test_non_numeric_chapter_is_used_verbatim(self, tmp_path):
        from routers.api.media import _chapter_video
        d = self._dir_with(tmp_path, 'Serie_extra.mp4')
        assert _chapter_video(d, 'extra').name == 'Serie_extra.mp4'

    def test_skips_dotfiles(self, tmp_path):
        from routers.api.media import _chapter_video
        (tmp_path / '.hidden_005.mp4').write_bytes(b'x')
        assert _chapter_video(tmp_path, '5') is None
