import base64

from sources.downloads import _PROVIDERS, _norm, _page_url


def test_page_url_accepts_direct_and_base64_remote():
    assert _page_url('https://host/video.mp4') == 'https://host/video.mp4'
    encoded = base64.urlsafe_b64encode(b'https://www.mp4upload.com/embed-abc.html').decode()
    assert _page_url(encoded) == 'https://www.mp4upload.com/embed-abc.html'
    assert _page_url('no-es-base64') == 'no-es-base64'


def test_provider_engine_per_host():
    assert _PROVIDERS[_norm('Mp4 Upload')][1] == 'multipart'
    assert _PROVIDERS[_norm('Streamwish')][1] == 'hls'
    assert _PROVIDERS[_norm('Mediafire')][1] == 'stream'
    assert _PROVIDERS[_norm('PDrain')][1] == 'curl'
    assert _PROVIDERS[_norm('TransferIt')][1] == 'curl'
