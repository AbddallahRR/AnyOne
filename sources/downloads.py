#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Motores de descarga y resolvers de hosts de vídeo.

Las fuentes de anime (jkanime, animeav1, …) heredan `DownloadMixin` y llaman
`download_video(servidor, page_url, filepath)`. Aquí vive una sola
implementación por host; ninguna fuente importa las tripas de otra.
"""

import base64
import glob
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from urllib.parse import urlsplit

from core.http_pool import HTTP_TIMEOUT, HttpPool

logger = logging.getLogger(__name__)

TIMEOUT_CURL = 1800   # 30 min por intento de descarga

# Cabeceras exigidas por el CDN de Mp4upload (sin Referer/Origin responde 403)
MP4UPLOAD_REFERER = 'https://www.mp4upload.com/'
MP4UPLOAD_ORIGIN = 'https://www.mp4upload.com'

# Descarga multiparte (cualquier host que acepte Range)
MULTIPART_CONNECTIONS = 4
MULTIPART_SEGMENT_SIZE = 8 * 1024 * 1024   # 8 MB por segmento
MULTIPART_MIN_SIZE = 1024 * 1024           # < 1 MB no vale la pena partir
MULTIPART_MAX_SEGMENTS = 256


@dataclass
class DownloadTarget:
    """URL directa resuelta, lista para que un motor la descargue."""
    url: str
    referer: str = ''
    origin: str = ''
    size: int | None = None


def _norm(name: str) -> str:
    return (name or '').lower().replace(' ', '')


# nombre normalizado -> (método resolver del mixin, motor, reintentos)
_PROVIDERS = {
    'mediafire':   ('_resolve_mediafire',   'curl',      1),
    'mp4upload':   ('_resolve_mp4upload',   'curl',      2),   # token del CDN caduca rápido
    'mixdrop':     ('_resolve_mixdrop',     'curl',      3),
    'streamwish':  ('_resolve_wish_hls',    'hls',       1),
    'vidhide':     ('_resolve_wish_hls',    'hls',       1),
    'mega':        ('_resolve_mega',        'curl',      1),
    'voe':         ('_resolve_voe',         'curl',      1),
    'streamtape':  ('_resolve_streamtape',  'curl',      1),
    'filemoon':    ('_resolve_filemoon',    'curl',      1),
    'savefiles':   ('_resolve_savefiles',   'curl',      1),
    '1fichier':    ('_resolve_1fichier',    'curl',      1),
    'pixeldrain':  ('_resolve_pixeldrain',  'curl',      2),
    'pdrain':      ('_resolve_pixeldrain',  'curl',      2),
    'transfer.it': ('_resolve_transferit',  'curl',      2),
    'transferit':  ('_resolve_transferit',  'curl',      2),
}


def _as_target(value) -> DownloadTarget:
    return value if isinstance(value, DownloadTarget) else DownloadTarget(url=value)


def _page_url(value: str) -> str:
    """Acepta una URL directa o el `remote` base64 URL-safe de jkanime."""
    if not value or value.startswith('http'):
        return value
    try:
        decoded = base64.b64decode(value.replace('-', '+').replace('_', '/')).decode('utf-8')
    except Exception:
        return value
    return decoded if decoded.startswith('http') else value


def _split_ranges(size: int, segment_size: int = MULTIPART_SEGMENT_SIZE) -> list[tuple[int, int]]:
    """Parte [0, size) en rangos consecutivos sin huecos ni solapes."""
    if size <= 0:
        return []
    if -(-size // segment_size) > MULTIPART_MAX_SEGMENTS:
        segment_size = -(-size // MULTIPART_MAX_SEGMENTS)
    return [
        (start, min(size, start + segment_size) - 1)
        for start in range(0, size, segment_size)
    ]


def _split_packed_args(expr: str) -> list[str]:
    """Divide los argumentos de un eval(function(...)('...',a,c,k,0,{})) respetando strings y paréntesis."""
    parts: list[str] = []
    depth, cur, in_str = 0, '', None
    i = 0
    while i < len(expr):
        ch = expr[i]
        if in_str is not None:
            cur += ch
            if ch == '\\':
                i += 2 if i + 1 < len(expr) else 1
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in "'\"":
            in_str, cur = ch, cur + ch
            i += 1
            continue
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if ch == ',' and depth == 0:
            parts.append(cur)
            cur = ''
        else:
            cur += ch
        i += 1
    if cur.strip():
        parts.append(cur)
    return parts


def _unpack_packed_js(html: str) -> list[str]:
    """Desofusca bloques `eval(function(p,a,c,k,e,d){...return p}('...',a,c,k.split('|'),0,{}))`
    (Dean Edwards packer). Devuelve cada bloque decodificado, no ejecuta nada."""
    results: list[str] = []
    pos = 0
    while True:
        idx = html.find("return p}('", pos)
        if idx < 0:
            break
        parts = _split_packed_args(html[idx + 10: idx + 30000])
        if len(parts) >= 4:
            p = parts[0].strip()
            if p.startswith("'") and p.endswith("'"):
                p = p[1:-1].replace("\\'", "'")
            try:
                a = int(parts[1].strip())
                c = int(parts[2].strip())
            except ValueError:
                pos = idx + 10
                continue
            k = parts[3].strip()
            if k.startswith("'") and k.endswith("'"):
                k = k[1:-1].replace("\\'", "'")
            k_list = k.split('|')

            def _packed_key(i: int) -> str:
                s = ''
                while True:
                    r = i % a
                    i //= a
                    s = (chr(r + 29) if r > 35 else '0123456789abcdefghijklmnopqrstuvwxyz'[r]) + s
                    if i == 0:
                        break
                return s

            for i in range(c):
                key = _packed_key(i)
                val = k_list[i] if i < len(k_list) else key
                p = re.sub(
                    r'(?<![A-Za-z0-9_])' + re.escape(key) + r'(?![A-Za-z0-9_])',
                    lambda m, v=val: v,
                    p,
                )
            results.append(p)
        pos = idx + 10
    return results


class DownloadMixin:
    """Motores de descarga + resolución de hosts, compartidos por las fuentes."""

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------

    def has_provider(self, server: str) -> bool:
        return _norm(server) in _PROVIDERS

    def download_video(self, server: str, page_url: str, filepath: str,
                       progress_cb=None) -> str:
        """Resuelve `server` y descarga `page_url` en `filepath`.

        Reintenta re-resolviendo el enlace (los tokens de algunos CDN
        caducan rápido) y limpia el parcial entre intentos.
        """
        provider = _PROVIDERS.get(_norm(server))
        if not provider:
            raise Exception(f"Servidor no soportado: {server}")
        resolver_name, kind, retries = provider
        resolve = getattr(self, resolver_name)

        os.makedirs(os.path.dirname(filepath) or '.', exist_ok=True)
        last_error = None
        for attempt in range(retries):
            try:
                target = _as_target(resolve(_page_url(page_url)))
                if (target.size and os.path.exists(filepath)
                        and os.path.getsize(filepath) == target.size):
                    logger.info(f"{server}: archivo ya completo, reutilizando: {filepath}")
                    return filepath
                return self._download_target(target, filepath, kind, progress_cb)
            except Exception as exc:
                last_error = exc
                if attempt + 1 >= retries:
                    break
                logger.warning(f"{server}: intento {attempt + 1} falló ({exc}), re-resolviendo")
                if os.path.exists(filepath):
                    os.remove(filepath)
        raise last_error

    def _download_target(self, target: DownloadTarget, filepath: str, kind: str,
                         progress_cb=None) -> str:
        if kind == 'stream':
            return self._download_stream(target.url, filepath,
                                         referer=target.referer or None,
                                         progress_cb=progress_cb)
        if kind == 'hls':
            return self._download_hls(target.url, filepath,
                                      referer=target.referer or None,
                                      progress_cb=progress_cb)
        return self._download_curl_multipart(
            target.url, filepath,
            referer=target.referer, origin=target.origin,
            progress_cb=progress_cb, expected=target.size,
        )

    # ------------------------------------------------------------------
    # Motores
    # ------------------------------------------------------------------

    def _download_stream(self, url: str, filepath: str,
                         referer: str | None = None, progress_cb=None) -> str:
        """Descarga un MP4 via requests con streaming.

        Elimina el archivo si falla a mitad.
        """
        headers = {**self._headers}
        if referer:
            headers['Referer'] = referer

        _cb_throttle = [0.0]
        _cb_interval = 0.5

        def _emit(downloaded: int, total: int | None) -> None:
            if not progress_cb:
                return
            now = time.monotonic()
            if now - _cb_throttle[0] >= _cb_interval:
                _cb_throttle[0] = now
                progress_cb(downloaded, total, 'Descargando video')

        with HttpPool.get_session().get(url, headers=headers, stream=True, timeout=60) as r:
            r.raise_for_status()
            total = int(r.headers.get('content-length', 0)) or None
            downloaded = 0
            with open(filepath, 'wb') as f:
                for chunk in r.iter_content(8192):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total:
                            logger.debug(f"Progreso: {downloaded/total*100:.1f}%")
                        _emit(downloaded, total)
        return filepath

    def _validate_mp4(self, filepath: str) -> None:
        """Falla si el archivo no es un MP4 real (tamaño mínimo + `ftyp`)."""
        actual = os.path.getsize(filepath) if os.path.exists(filepath) else 0
        if actual < 10240:
            logger.warning(f"Archivo demasiado pequeño ({actual} bytes), probablemente no es video")
            if os.path.exists(filepath):
                os.remove(filepath)
            raise Exception(f"Descarga inválida: archivo de {actual} bytes no es un video válido")
        try:
            with open(filepath, 'rb') as f:
                magic = f.read(12)
        except (OSError, IOError) as exc:
            raise Exception("No se pudo leer archivo descargado") from exc
        if len(magic) >= 8 and magic[4:8] != b'ftyp':
            logger.warning(f"Archivo no es MP4 válido (magic: {magic[:8]!r})")
            os.remove(filepath)
            raise Exception("Descarga inválida: el archivo no tiene formato MP4")

    def _run_curl_with_progress(self, cmd: list[str], filepath: str,
                                expected: int | None, progress_cb, timeout: int) -> None:
        """Ejecuta curl (Popen) y reporta progreso muestreando el tamaño del archivo."""
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    rc = proc.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        proc.kill()
                        proc.wait()
                        raise subprocess.TimeoutExpired(cmd, timeout)
                    if progress_cb:
                        size = os.path.getsize(filepath) if os.path.exists(filepath) else 0
                        progress_cb(size, expected, 'Descargando video')
        finally:
            if proc.poll() is None:
                proc.kill()
        if rc != 0:
            raise subprocess.CalledProcessError(rc, cmd)

    def _download_curl(self, url: str, filepath: str,
                       referer: str = '', origin: str = '',
                       progress_cb=None, expected: int | None = None) -> str:
        """
        Descarga con curl. Soporta reanudación (-C -).
        Reintenta una vez si el archivo queda incompleto.
        """
        os.makedirs(os.path.dirname(filepath) or '.', exist_ok=True)

        cmd = [
            'curl', '-L', '-k', '-C', '-',
            '-o', filepath,
            '--fail', '--progress-bar',
            '--connect-timeout', '60',
            '--max-time', str(TIMEOUT_CURL),
            '--header', f'User-Agent: {self.UA}',
            '--header', 'Accept: */*',
        ]
        if referer:
            cmd += ['--header', f'Referer: {referer}']
        if origin:
            cmd += ['--header', f'Origin: {origin}']
        cmd.append(url)

        # Tamaño esperado (para verificar integridad)
        if expected is None:
            try:
                head = self.scraper.head(
                    url,
                    headers={**self._headers, 'Referer': referer, 'Origin': origin},
                    timeout=HTTP_TIMEOUT,
                )
                if head.status_code == 200:
                    expected = int(head.headers.get('content-length', 0)) or None
            except Exception:
                pass

        for attempt in range(2):
            try:
                self._run_curl_with_progress(cmd, filepath, expected, progress_cb, TIMEOUT_CURL)
            except subprocess.TimeoutExpired:
                logger.warning(f"curl timeout en intento {attempt + 1}")
                if attempt == 1:
                    raise Exception("Descarga incompleta tras dos intentos (timeout)")
                continue
            except subprocess.CalledProcessError as exc:
                raise Exception(f"curl error: {exc}") from exc

            # Verificar tamaño
            actual = os.path.getsize(filepath) if os.path.exists(filepath) else 0
            if expected and actual < expected:
                logger.warning(f"Archivo incompleto ({actual}/{expected} bytes), reintentando…")
                continue

            self._validate_mp4(filepath)
            break

        return filepath

    def _probe_range(self, url: str, headers: dict) -> tuple[bool, int | None]:
        """Comprueba soporte de rangos y tamaño con un GET de 1 byte."""
        try:
            with HttpPool.get_session().get(
                url, headers={**headers, 'Range': 'bytes=0-0'},
                stream=True, timeout=HTTP_TIMEOUT,
            ) as resp:
                if resp.status_code == 206:
                    total = resp.headers.get('content-range', '').rsplit('/', 1)[-1]
                    return True, int(total) if total.isdigit() else None
                if resp.status_code == 200:
                    size = int(resp.headers.get('content-length', 0) or 0)
                    return False, size or None
        except Exception as exc:
            logger.debug(f"Probe de rangos falló: {exc}")
        return False, None

    def _download_segment(self, url: str, part_file: str, start: int, end: int,
                          referer: str, origin: str, emit) -> None:
        """Descarga el rango cerrado [start, end] a `part_file`."""
        cmd = [
            'curl', '-L', '-k',
            '-o', part_file,
            '--fail',
            '--connect-timeout', '60',
            '--max-time', str(TIMEOUT_CURL),
            '--header', f'User-Agent: {self.UA}',
            '--header', 'Accept: */*',
            '--header', f'Range: bytes={start}-{end}',
        ]
        if referer:
            cmd += ['--header', f'Referer: {referer}']
        if origin:
            cmd += ['--header', f'Origin: {origin}']
        cmd.append(url)

        expected = end - start + 1
        for attempt in range(2):
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + TIMEOUT_CURL
            try:
                while True:
                    try:
                        rc = proc.wait(timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= deadline:
                            proc.kill()
                            proc.wait()
                            raise subprocess.TimeoutExpired(cmd, TIMEOUT_CURL)
                        emit()
            finally:
                if proc.poll() is None:
                    proc.kill()
            if rc == 0:
                break
            # 56 = CURLE_RECV_ERROR (red transitoria), reintentar una vez
            if rc == 56 and attempt == 0:
                logger.warning(f"Segmento {start}-{end}: error 56, reintentando")
                if os.path.exists(part_file):
                    os.remove(part_file)
                time.sleep(1)
                continue
            raise subprocess.CalledProcessError(rc, cmd)

        actual = os.path.getsize(part_file) if os.path.exists(part_file) else 0
        if actual != expected:
            raise Exception(f"Segmento {start}-{end} incompleto: {actual} != {expected}")

    def _download_curl_multipart(self, url: str, filepath: str,
                                 referer: str = '', origin: str = '',
                                 progress_cb=None, expected: int | None = None) -> str:
        """Descarga por segmentos en paralelo, con fallback a una conexión.

        Solo se usa si el host acepta `Range`. Si el probe falla, el archivo
        es pequeño o algún segmento se cae (403/429/timeout), se descarga
        entero con `_download_curl`.
        """
        os.makedirs(os.path.dirname(filepath) or '.', exist_ok=True)

        headers = {**self._headers}
        if referer:
            headers['Referer'] = referer
        if origin:
            headers['Origin'] = origin

        supports, probed = self._probe_range(url, headers)
        size = probed or expected
        ranges = _split_ranges(size) if supports and size and size >= MULTIPART_MIN_SIZE else []
        if len(ranges) < 2:
            logger.debug(f"Multipart no aplicable (size={size}, segmentos={len(ranges)})")
            return self._download_curl(url, filepath, referer=referer, origin=origin,
                                      progress_cb=progress_cb, expected=size)

        # Restos de una ejecución interrumpida
        for stale in glob.glob(f"{filepath}.part*"):
            os.remove(stale)

        part_files = [f"{filepath}.part{i:03d}" for i in range(len(ranges))]
        last_emit = [0.0]
        stop = threading.Event()
        work = queue.Queue()
        for i in range(len(ranges)):
            work.put(i)

        def emit() -> None:
            if not progress_cb:
                return
            now = time.monotonic()
            if now - last_emit[0] < 0.5:
                return
            last_emit[0] = now
            total = 0
            for p in part_files:
                try:
                    total += os.path.getsize(p)
                except OSError:
                    pass
            progress_cb(min(total, size), size, 'Descargando video (multi)')

        def worker() -> None:
            while not stop.is_set():
                try:
                    i = work.get_nowait()
                except queue.Empty:
                    return
                start, end = ranges[i]
                self._download_segment(url, part_files[i], start, end,
                                       referer, origin, emit)

        try:
            n_workers = min(MULTIPART_CONNECTIONS, len(ranges))
            with ThreadPoolExecutor(max_workers=n_workers) as executor:
                futures = [executor.submit(worker) for _ in range(n_workers)]
                for fut in as_completed(futures):
                    try:
                        fut.result()
                    except Exception:
                        stop.set()   # que los demás no cojan más segmentos
                        raise
        except Exception as exc:
            for pf in part_files:
                if os.path.exists(pf):
                    os.remove(pf)
            logger.warning(f"Multipart falló ({exc}), fallback a una conexión")
            return self._download_curl(url, filepath, referer=referer, origin=origin,
                                      progress_cb=progress_cb, expected=size)

        try:
            # ponytail: partes + concat usa 2x disco durante la descarga.
            # Escribir posicional (pwrite) si el espacio llega a molestar.
            with open(filepath, 'wb') as out:
                for pf in part_files:
                    with open(pf, 'rb') as f:
                        shutil.copyfileobj(f, out)
        finally:
            for pf in part_files:
                if os.path.exists(pf):
                    os.remove(pf)

        actual = os.path.getsize(filepath) if os.path.exists(filepath) else 0
        if actual < size:
            logger.warning(f"Archivo final incompleto ({actual}/{size}), fallback")
            if os.path.exists(filepath):
                os.remove(filepath)
            return self._download_curl(url, filepath, referer=referer, origin=origin,
                                      progress_cb=progress_cb, expected=size)

        self._validate_mp4(filepath)
        if progress_cb:
            progress_cb(size, size, 'Descargando video (multi)')
        return filepath

    def _download_hls(self, url: str, filepath: str,
                      referer: str | None = None, progress_cb=None) -> str:
        """Descarga un stream HLS (m3u8) a MP4 usando ffmpeg."""
        if not shutil.which('ffmpeg'):
            raise Exception("ffmpeg no está instalado (requerido para HLS)")
        os.makedirs(os.path.dirname(filepath) or '.', exist_ok=True)
        headers = [f'User-Agent: {self.UA}']
        if referer:
            headers.append(f'Referer: {referer}')
        cmd = [
            'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-headers', '\r\n'.join(headers) + '\r\n',
            '-rw_timeout', '30000000',
            '-i', url,
            '-c', 'copy', '-bsf:a', 'aac_adtstoasc',
            filepath,
        ]
        if progress_cb:
            progress_cb(0, None, 'Descargando HLS')
        try:
            subprocess.run(cmd, check=True, timeout=TIMEOUT_CURL)
        except subprocess.TimeoutExpired as exc:
            raise Exception("Timeout descargando HLS") from exc
        except subprocess.CalledProcessError as exc:
            raise Exception(f"ffmpeg no pudo descargar el HLS: {exc}") from exc
        if not os.path.exists(filepath) or os.path.getsize(filepath) < 10240:
            raise Exception("El archivo HLS descargado no es válido")
        return filepath

    # ------------------------------------------------------------------
    # Resolvers (page_url -> DownloadTarget)
    # ------------------------------------------------------------------

    def _resolve_mediafire(self, page_url: str) -> DownloadTarget:
        """Devuelve la URL directa de descarga de Mediafire."""
        logger.debug(f"Mediafire: página remota {page_url}")
        resp = self._get(page_url)
        if resp.status_code >= 400:
            raise Exception(f"Mediafire devolvió HTTP {resp.status_code}")
        html = resp.text

        m = re.search(r'<a[^>]+id="downloadButton"[^>]+href="([^"]+)"', html)
        if m:
            return DownloadTarget(m.group(1))
        m = re.search(r'https://download[^"\']+\.mp4', html)
        if m:
            return DownloadTarget(m.group(0))
        raise Exception("No se encontró enlace de descarga en Mediafire")

    def _resolve_mp4upload(self, page_url: str) -> DownloadTarget:
        """Obtiene la URL directa de Mp4upload via yt-dlp.

        El CDN de Mp4upload exige cabeceras Referer/Origin; sin ellas
        responde HTTP 403. La URL extraída (token de corta vida) se valida
        con un GET de rango pequeño usando esas cabeceras, porque el CDN no
        siempre responde a HEAD.
        """
        m = re.search(r'mp4upload\.com/(?:embed-)?([a-z0-9]+?)(?:\.html)?/?$', page_url)
        if m:
            page_url = f"https://www.mp4upload.com/embed-{m.group(1)}.html"
        logger.debug(f"Mp4upload: embed URL {page_url}")
        try:
            result = subprocess.run(
                ['yt-dlp', '-g', '--no-warnings',
                 '--referer', MP4UPLOAD_REFERER,
                 '--add-header', f'Origin:{MP4UPLOAD_ORIGIN}',
                 page_url],
                capture_output=True, text=True, timeout=60, check=False,
            )
        except FileNotFoundError:
            raise Exception("yt-dlp no está instalado")

        if result.returncode != 0:
            raise Exception(f"yt-dlp falló: {result.stderr.strip()}")
        url = result.stdout.strip().split('\n')[0]
        if not url.startswith('http'):
            raise Exception(f"yt-dlp devolvió URL inválida: {url!r}")

        # Si yt-dlp cayó en el extractor genérico y devolvió la página embed,
        # no es una URL directa de video (archivo muerto o requiere login).
        if re.search(r'\.html?($|[?#])', url) or '/embed-' in url:
            raise Exception(f"Mp4upload: yt-dlp devolvió la página embed, no un video: {url}")

        self._validate_mp4upload_url(url)
        return DownloadTarget(url, MP4UPLOAD_REFERER, MP4UPLOAD_ORIGIN)

    def _validate_mp4upload_url(self, url: str) -> None:
        """Valida que la URL directa del CDN de Mp4upload sirva video.

        Primero intenta un GET con Range (bytes=0-0) enviando Referer/Origin;
        si el CDN no responde a ese GET, cae en HEAD con las mismas cabeceras.
        """
        headers = {
            **self._headers,
            'Referer': MP4UPLOAD_REFERER,
            'Origin': MP4UPLOAD_ORIGIN,
        }
        status, ct, cl = 0, '', 0
        try:
            with HttpPool.get_session().get(
                url, headers={**headers, 'Range': 'bytes=0-0'},
                stream=True, timeout=HTTP_TIMEOUT,
            ) as resp:
                status = resp.status_code
                ct = resp.headers.get('content-type', '')
                cr = resp.headers.get('content-range', '')
                if 'bytes' in cr:
                    total = cr.rsplit('/', 1)[-1]
                    if total.isdigit():
                        cl = int(total)
        except Exception as exc:
            logger.debug(f"Mp4upload: GET con rango no validó URL ({exc}), probando HEAD")

        if status >= 400 or not ct or 'html' in ct:
            try:
                head = self.scraper.head(url, headers=headers, timeout=HTTP_TIMEOUT)
                status = head.status_code
                ct = head.headers.get('content-type', '')
                cl = int(head.headers.get('content-length', 0) or 0)
            except Exception as exc:
                logger.debug(f"Mp4upload: HEAD tampoco validó URL: {exc}")

        if status >= 400:
            raise Exception(f"Mp4upload: URL devolvió HTTP {status}")
        if 'html' in ct:
            raise Exception("Mp4upload: URL devolvió HTML en vez de video")
        if cl and cl < 10240:
            raise Exception(f"Mp4upload: archivo demasiado pequeño ({cl} bytes)")

    def _resolve_mixdrop(self, page_url: str) -> DownloadTarget:
        """Resuelve el MP4 directo de Mixdrop y el referer a usar en la descarga.

        El embed guarda la URL en `MDCore.wurl` dentro de un script ofuscado
        con el packer; se desofusca y se toma el valor de `wurl`.
        """
        resp = self._get(page_url)
        referer = resp.url
        origin = f"{urlsplit(referer).scheme}://{urlsplit(referer).netloc}"
        decoded = _unpack_packed_js(resp.text)
        for block in decoded:
            m = re.search(r'MDCore\.wurl\s*=\s*"(//[^"]+)"', block)
            if m:
                return DownloadTarget('https:' + m.group(1), referer, origin)
        m = re.search(r'MDCore\.wurl\s*=\s*"(//[^"]+)"', resp.text)
        if m:
            return DownloadTarget('https:' + m.group(1), referer, origin)
        # Fallback: buscar URL MP4 directa en el HTML
        m = re.search(r'(https?://[^"\']+\.mp4[^"\']*)', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        raise Exception("No se pudo extraer la URL directa de Mixdrop")

    def _resolve_mega(self, page_url: str) -> DownloadTarget:
        """Resuelve el enlace directo de Mega (mega.nz o similar)."""
        resp = self._get(page_url)
        referer = resp.url
        origin = f"{urlsplit(referer).scheme}://{urlsplit(referer).netloc}"
        m = re.search(r'(https?://mega\.nz/[^"\']+)', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        m = re.search(r'<a[^>]+id="downloadButton"[^>]+href="([^"]+)"', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        m = re.search(r'(https?://[^"\']+\.(?:mp4|mkv|avi)[^"\']*)', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        raise Exception("No se pudo extraer enlace directo de Mega")

    def _resolve_voe(self, page_url: str) -> DownloadTarget:
        """Resuelve el MP4 directo de VOE (voe.sx)."""
        resp = self._get(page_url)
        referer = resp.url
        origin = f"{urlsplit(referer).scheme}://{urlsplit(referer).netloc}"
        decoded = _unpack_packed_js(resp.text)
        haystack = '\n'.join(decoded) + '\n' + resp.text
        m = re.search(r'"file"\s*:\s*"(https://[^"]+)"', haystack)
        if m:
            url = m.group(1).replace('\\/', '/')
            return DownloadTarget(url, referer, origin)
        m = re.search(r'(https?://[^"\']+\.mp4[^"\']*)', haystack)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        raise Exception("No se pudo extraer enlace directo de VOE")

    def _resolve_streamtape(self, page_url: str) -> DownloadTarget:
        """Resuelve el MP4 directo de Streamtape."""
        resp = self._get(page_url)
        referer = resp.url
        origin = f"{urlsplit(referer).scheme}://{urlsplit(referer).netloc}"
        m = re.search(r"robotlink\s*=\s*'([^']+)'\s*\+\s*\('([^']+)'\)", resp.text)
        if m:
            base = m.group(1)
            token = m.group(2)[1:]  # substring(1)
            return DownloadTarget(base + token, referer, origin)
        decoded = _unpack_packed_js(resp.text)
        haystack = '\n'.join(decoded) + '\n' + resp.text
        m = re.search(r"robotlink\s*=\s*'([^']+)'\s*\+\s*\('([^']+)'\)", haystack)
        if m:
            base = m.group(1)
            token = m.group(2)[1:]
            return DownloadTarget(base + token, referer, origin)
        m = re.search(r'(https?://[^"\']+\.mp4[^"\']*)', haystack)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        raise Exception("No se pudo extraer enlace directo de Streamtape")

    def _resolve_filemoon(self, page_url: str) -> DownloadTarget:
        """Resuelve el MP4 directo de Filemoon."""
        resp = self._get(page_url)
        referer = resp.url
        origin = f"{urlsplit(referer).scheme}://{urlsplit(referer).netloc}"
        m = re.search(r'<source[^>]+src="([^"]+)"[^>]*type="video/mp4"', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        m = re.search(r'(https?://[^"\']+\.mp4[^"\']*)', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        raise Exception("No se pudo extraer enlace directo de Filemoon")

    def _resolve_savefiles(self, page_url: str) -> DownloadTarget:
        """Resuelve el enlace directo de SaveFiles."""
        resp = self._get(page_url)
        referer = resp.url
        origin = f"{urlsplit(referer).scheme}://{urlsplit(referer).netloc}"
        m = re.search(r'<a[^>]+id="downloadButton"[^>]+href="([^"]+)"', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        m = re.search(r'(https?://[^"\']+\.mp4[^"\']*)', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        raise Exception("No se pudo extraer enlace directo de SaveFiles")

    def _resolve_1fichier(self, page_url: str) -> DownloadTarget:
        """Resuelve el enlace directo de 1Fichier."""
        resp = self._get(page_url)
        referer = resp.url
        origin = f"{urlsplit(referer).scheme}://{urlsplit(referer).netloc}"
        m = re.search(r'<a[^>]+id="downloadButton"[^>]+href="([^"]+)"', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        m = re.search(r'url\s*:\s*"(https://[^"]+)"', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        m = re.search(r'(https?://[^"\']+\.mp4[^"\']*)', resp.text)
        if m:
            return DownloadTarget(m.group(1), referer, origin)
        raise Exception("No se pudo extraer enlace directo de 1Fichier")

    def _resolve_wish_hls(self, page_url: str) -> DownloadTarget:
        """Extrae la URL HLS (m3u8) de los embeds de la familia "wish" (Streamwish/Vidhide)."""
        resp = self._get(page_url)
        referer = resp.url
        decoded = _unpack_packed_js(resp.text)
        haystack = '\n'.join(decoded) + '\n' + resp.text
        patterns = [
            r'https://[^"\'\\\s]+\.m3u8[^"\'\\\s]*',
            r'https://[^"\'\\\s]+\.txt[^"\'\\\s]*',
            r'"file"\s*:\s*"(https://[^"]+\.m3u8[^"]*)"',
            r'"src"\s*:\s*"(https://[^"]+\.m3u8[^"]*)"',
            r'source\s*:\s*"(https://[^"]+\.m3u8[^"]*)"',
            r'playlist\s*:\s*"(https://[^"]+\.m3u8[^"]*)"',
        ]
        hls_url = None
        for pattern in patterns:
            m = re.search(pattern, haystack)
            if m:
                hls_url = m.group(1) if m.groups() else m.group(0)
                break
        if not hls_url:
            m = re.search(r'(https?://[^"\']+\.m3u8[^"\']*)', resp.text)
            if m:
                hls_url = m.group(1)
        if not hls_url:
            raise Exception("No se pudo extraer URL HLS del embed")
        check = self.scraper.head(
            hls_url,
            headers={**self._headers, 'Referer': referer},
            timeout=HTTP_TIMEOUT,
            allow_redirects=True,
        )
        if check.status_code >= 400:
            check = self.scraper.get(
                hls_url,
                headers={**self._headers, 'Referer': referer},
                timeout=HTTP_TIMEOUT,
                allow_redirects=True,
                stream=True,
            )
            if check.status_code >= 400:
                raise Exception(f"El CDN HLS rechazó la petición (HTTP {check.status_code})")
        return DownloadTarget(hls_url, referer)

    def _resolve_pixeldrain(self, page_url: str) -> DownloadTarget:
        """Resuelve el enlace directo de Pixeldrain (/u/<id>)."""
        m = re.search(r'pixeldrain\.com/u/([\w-]+)', page_url)
        if not m:
            raise Exception(f"Pixeldrain: URL no reconocida: {page_url}")
        return DownloadTarget(
            f"https://pixeldrain.com/api/file/{m.group(1)}?download",
            'https://pixeldrain.com/', 'https://pixeldrain.com',
        )

    _TRANSFERIT_API = 'https://bt7.api.mega.co.nz/cs'

    def _transferit_call(self, xh: str, payload: dict) -> dict:
        resp = self.scraper.post(
            f"{self._TRANSFERIT_API}?id=1&x={xh}",
            json=[payload],
            headers={'Origin': 'https://transfer.it', 'Referer': 'https://transfer.it/'},
            timeout=HTTP_TIMEOUT,
        )
        data = resp.json()
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise Exception(f"TransferIt: respuesta inválida: {data}")
        return data[0]

    def _transferit_direct(self, page_url: str) -> tuple[str, int | None]:
        """Resuelve un enlace transfer.it con la misma API MEGA del sitio."""
        m = re.search(r'transfer\.it/t/([\w-]+)', page_url)
        if not m:
            raise Exception(f"TransferIt: URL no reconocida: {page_url}")
        xh = m.group(1)
        info = self._transferit_call(xh, {'a': 'xi', 'xh': xh})
        if info.get('pw'):
            raise Exception("TransferIt: el enlace está protegido con contraseña")

        nodes = self._transferit_call(xh, {'a': 'f', 'c': 1, 'r': 1}).get('f') or []
        files = [n for n in nodes if n.get('t') == 0]
        if len(files) == 1:
            handle, size = files[0]['h'], files[0].get('s')
        elif files and info.get('z'):
            # Carpeta con varios archivos: el servidor solo ofrece el zip
            handle, size = info['z'], (info.get('size') or [None])[0]
        else:
            raise Exception("TransferIt: no se encontró el archivo")
        return f"{self._TRANSFERIT_API}/g?x={xh}&n={handle}&fn=video.mp4", size

    def _resolve_transferit(self, page_url: str) -> DownloadTarget:
        url, size = self._transferit_direct(page_url)
        return DownloadTarget(url, 'https://transfer.it/', 'https://transfer.it', size)
