#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import subprocess
import tempfile
from unittest.mock import MagicMock, patch

import pytest

from sources.downloads import MULTIPART_MAX_SEGMENTS, MULTIPART_SEGMENT_SIZE, _split_ranges
from sources.jkanime import JkanimeSource

MB = 1024 * 1024


def test_split_ranges_covers_file_without_gaps():
    size = 100_000_000
    ranges = _split_ranges(size)

    assert len(ranges) > 1
    assert ranges[0][0] == 0
    assert ranges[-1][1] == size - 1
    for i, (start, end) in enumerate(ranges):
        assert start <= end
        assert end - start + 1 <= MULTIPART_SEGMENT_SIZE
        if i:
            assert ranges[i - 1][1] + 1 == start


def test_split_ranges_caps_segment_count():
    size = 10 * 1024 * MB  # 10 GB
    ranges = _split_ranges(size)

    assert len(ranges) <= MULTIPART_MAX_SEGMENTS
    assert ranges[0][0] == 0
    assert ranges[-1][1] == size - 1
    for i in range(1, len(ranges)):
        assert ranges[i - 1][1] + 1 == ranges[i][0]


def test_multipart_fallback_without_range_support():
    src = JkanimeSource()
    with patch.object(src, '_probe_range', return_value=(False, 100 * MB)), \
         patch.object(src, '_download_curl', return_value='/tmp/test.mp4') as mock_single:
        result = src._download_curl_multipart('http://test.com/video.mp4', '/tmp/test.mp4')

    mock_single.assert_called_once()
    assert result == '/tmp/test.mp4'


def test_multipart_fallback_on_small_file():
    src = JkanimeSource()
    with patch.object(src, '_probe_range', return_value=(True, 500_000)), \
         patch.object(src, '_download_curl', return_value='/tmp/test.mp4') as mock_single:
        result = src._download_curl_multipart('http://test.com/video.mp4', '/tmp/test.mp4')

    mock_single.assert_called_once()
    assert result == '/tmp/test.mp4'


def test_multipart_fallback_on_unknown_size():
    src = JkanimeSource()
    with patch.object(src, '_probe_range', return_value=(False, None)), \
         patch.object(src, '_download_curl', return_value='/tmp/test.mp4') as mock_single:
        result = src._download_curl_multipart('http://test.com/video.mp4', '/tmp/test.mp4')

    mock_single.assert_called_once()
    assert result == '/tmp/test.mp4'


def test_multipart_fallback_on_segment_error():
    src = JkanimeSource()
    boom = MagicMock(side_effect=Exception('403'))
    with patch.object(src, '_probe_range', return_value=(True, 100 * MB)), \
         patch.object(src, '_download_segment', boom), \
         patch.object(src, '_download_curl', return_value='/tmp/test.mp4') as mock_single:
        result = src._download_curl_multipart('http://test.com/video.mp4', '/tmp/test.mp4')

    mock_single.assert_called_once()
    assert result == '/tmp/test.mp4'


def test_segment_uses_range_and_referer_headers(tmp_path, monkeypatch):
    src = JkanimeSource()
    seen = {}

    class FakeProc:
        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

        def kill(self):
            pass

    def fake_popen(cmd, **kwargs):
        seen['cmd'] = cmd
        return FakeProc()

    monkeypatch.setattr('sources.downloads.subprocess.Popen', fake_popen)
    part = tmp_path / 'video.mp4.part000'
    part.write_bytes(b'x' * 10)

    src._download_segment('http://test.com/video.mp4', str(part), 0, 9,
                          referer='https://ref/', origin='https://origin', emit=lambda: None)

    cmd = seen['cmd']
    assert 'Range: bytes=0-9' in cmd
    assert 'Referer: https://ref/' in cmd
    assert 'Origin: https://origin' in cmd


def test_mp4upload_uses_multipart():
    """Test that mp4upload download uses the multipart engine."""
    src = JkanimeSource()

    with patch.object(src, '_resolve_mp4upload', return_value='http://test.com/video.mp4'):
        with patch.object(src, '_download_curl_multipart', return_value='/tmp/test.mp4') as mock_multi:
            with patch.object(src, '_fetch_episode_html', return_value='''
                <html>
                    <script>var servers = [{"server": "Mp4upload", "remote": "encoded",
                        "slug": "", "variant": "SUB"}];</script>
                </html>
            '''):
                with tempfile.TemporaryDirectory() as tmpdir:
                    result = src.download_chapter_sync('test-anime', '1', tmpdir, '1')

                    mock_multi.assert_called_once()
                    assert result == '/tmp/test.mp4'


@pytest.mark.integration
def test_real_mp4upload_download():
    """
    Integration test with real mp4upload URL.

    This test requires:
    - Network access
    - A valid mp4upload embed URL (from jkanime episode page)

    Run manually with: pytest tests/test_mp4upload_multipart.py::test_real_mp4upload_download -v -m integration
    """
    test_url = os.environ.get('MP4UPLOAD_TEST_URL')

    if not test_url:
        pytest.skip("MP4UPLOAD_TEST_URL environment variable not set")

    src = JkanimeSource()

    with tempfile.TemporaryDirectory() as tmpdir:
        filepath = os.path.join(tmpdir, 'test_video.mp4')

        # This should download the video using the multi-connection approach
        result = src._download_curl_multipart(
            test_url, filepath,
            referer='https://www.mp4upload.com/',
            origin='https://www.mp4upload.com',
        )

        # Verify file exists and is valid MP4
        assert os.path.exists(result)
        assert os.path.getsize(result) > 10240

        # Verify magic bytes
        with open(result, 'rb') as f:
            magic = f.read(12)
        assert len(magic) >= 8
        assert magic[4:8] == b'ftyp'


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
