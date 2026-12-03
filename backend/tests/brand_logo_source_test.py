import io
import socket
from contextlib import contextmanager

import pytest
from PIL import Image

from app.services import brand_logo_source as source


def test_remote_fetch_connects_to_validated_address_and_keeps_tls_name(monkeypatch):
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('93.184.215.14', 443)),
    ])
    calls = []

    @contextmanager
    def request(url, address):
        calls.append((url.hostname, address, url.path))
        yield 200, {'Content-Type': 'image/png'}, io.BytesIO(b'image')

    monkeypatch.setattr(source, '_open_pinned', request)
    assert source.fetch_logo('https://brand.example/logo.png') == (b'image', 'image/png')
    assert calls == [('brand.example', '93.184.215.14', '/logo.png')]


def test_redirect_is_validated_before_the_second_request(monkeypatch):
    def resolve(host, *args, **kwargs):
        address = '93.184.215.14' if host == 'brand.example' else '127.0.0.1'
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, '', (address, 443))]

    attempts = []

    @contextmanager
    def request(url, address):
        attempts.append(address)
        yield 302, {'Location': 'https://private.example/logo.png'}, io.BytesIO()

    monkeypatch.setattr(socket, 'getaddrinfo', resolve)
    monkeypatch.setattr(source, '_open_pinned', request)
    with pytest.raises(ValueError):
        source.fetch_logo('https://brand.example/logo.png')
    assert attempts == ['93.184.215.14']


def test_https_pool_uses_the_ip_socket_with_verified_original_sni(monkeypatch):
    from urllib.parse import urlsplit

    calls = {}

    class Response(io.BytesIO):
        status = 200
        headers = {}

    class Pool:
        def __init__(self, address, **options):
            calls['pool'] = (address, options)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def urlopen(self, method, path, **options):
            calls['request'] = (method, path, options)
            return Response(b'example')

    monkeypatch.setattr(source.urllib3, 'HTTPSConnectionPool', Pool)
    with source._open_pinned(urlsplit('https://brand.example/logo.png?variant=main'), '93.184.215.14'):
        pass
    address, tls = calls['pool']
    assert address == '93.184.215.14'
    assert tls['server_hostname'] == tls['assert_hostname'] == 'brand.example'
    assert tls['cert_reqs'] == 'CERT_REQUIRED' and tls['retries'] is False
    method, url, request = calls['request']
    assert (method, url) == ('GET', '/logo.png?variant=main')
    assert request['headers'] == {'Host': 'brand.example', 'Accept-Encoding': 'identity'}
    assert request['redirect'] is request['preload_content'] is request['decode_content'] is False


@pytest.mark.parametrize('svg', [
    b'<!DOCTYPE svg><svg viewBox="0 0 2 2"/>',
    b'<svg viewBox="0 0 2 2"><image href="file:///somewhere"/></svg>',
    b'<svg viewBox="0 0 2 2"><path style="fill:url(https://brand.example/a)"/></svg>',
    b'<svg viewBox="0 0 2 2"><style>@import "https://brand.example/a";</style></svg>',
    b'<svg viewBox="0 0 2 2"><style>.a { fill: url(https://brand.example/a) }</style></svg>',
    b'<svg viewBox="0 0 2 2"><foreignObject/></svg>',
])
def test_svg_with_unsupported_resources_is_rejected(svg):
    with pytest.raises(ValueError):
        source.rasterize_logo_svg(svg)


def test_static_svg_preserves_color_and_aspect_ratio():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 2"><style>.brand { fill: #f13c20 }</style><rect class="brand" width="4" height="2"/></svg>'
    data = source.rasterize_logo_svg(svg)
    with Image.open(io.BytesIO(data)) as image:
        assert image.width == image.height * 2
        assert image.convert('RGB').getpixel((5, 5)) == (241, 60, 32)


def test_legacy_type_uses_content_instead_of_an_incorrect_extension():
    output = io.BytesIO()
    Image.new('RGB', (12, 8), 'red').save(output, 'PNG')
    assert source._extension(output.getvalue()) == '.png'
