"""Bounded source reader and renderer for the isolated logo subprocess."""

import base64
import ipaddress
import json
import re
import socket
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import SplitResult, urljoin, urlsplit
from xml.etree import ElementTree

import urllib3

MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_SVG_ELEMENTS = 1500
SVG_NS = 'http://www.w3.org/2000/svg'
XLINK_NS = 'http://www.w3.org/1999/xlink'
SVG_ELEMENTS = set('''svg g defs symbol use path rect circle ellipse line polyline polygon
    title desc clipPath mask linearGradient radialGradient stop style'''.split())
SVG_ATTRIBUTES = set('''id viewBox width height x y x1 y1 x2 y2 r rx ry cx cy fx fy fr d points transform
    fill fill-opacity fill-rule stroke stroke-opacity stroke-width stroke-linecap stroke-linejoin
    stroke-miterlimit stroke-dasharray stroke-dashoffset opacity color clip-path clip-rule mask
    vector-effect preserveAspectRatio gradientUnits gradientTransform spreadMethod offset stop-color
    stop-opacity clipPathUnits maskUnits maskContentUnits version display visibility style href class'''.split())
CSS_PROPERTIES = set('''color fill fill-opacity fill-rule stroke stroke-opacity stroke-width stroke-linecap stroke-linejoin
    stroke-miterlimit stroke-dasharray stroke-dashoffset opacity stop-color stop-opacity clip-path clip-rule mask
    display visibility'''.split())
MIME_EXTENSIONS = {
    'image/png': '.png', 'image/jpeg': '.jpeg', 'image/webp': '.webp',
    'image/bmp': '.bmp', 'image/x-ms-bmp': '.bmp', 'image/svg+xml': '.svg',
}
CSS_ID = r'[^\W\d][\w.:-]{0,127}'
LOCAL_REFERENCE = '#' + CSS_ID
VISUAL_VALUE = re.compile(r'''(?:[\w\d .,%+()#-]+|url\(\s*['"]?''' + LOCAL_REFERENCE + r'''['"]?\s*\))\Z''')
CSS_RULE = re.compile(r'\s*([.#]' + CSS_ID + r'(?:\s*,\s*[.#]' + CSS_ID + r')*)\s*\{([^{}]*)\}')


def _validated_target(raw: str) -> tuple[SplitResult, str]:
    if len(raw) > 4096 or any(ord(char) < 33 or char == '\\' for char in raw):
        raise ValueError('Invalid source URL')
    url = urlsplit(raw)
    port = {'http': 80, 'https': 443}.get(url.scheme)
    if port is None or not url.hostname or url.username is not None or url.password is not None:
        raise ValueError('Invalid source URL scheme or authority')
    host = url.hostname.rstrip('.').encode('idna').decode('ascii')
    if url.port not in (None, port) or not re.fullmatch(r'[a-z0-9.-]+', host) or '.' not in host:
        raise ValueError('Invalid source URL host or port')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError('Source URL requires a DNS name')
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = tuple(dict.fromkeys(ipaddress.ip_address(record[4][0]) for record in records))
    if not addresses or any(
        not address.is_global or address.is_multicast or address.is_reserved
        or (address.version == 6 and (
            address not in ipaddress.ip_network('2000::/3') or address.sixtofour or address.teredo
        ))
        for address in addresses
    ):
        raise ValueError('Logo source does not resolve exclusively to public unicast addresses')
    # Prefer IPv4 where a container has no working IPv6 route.
    address = min(addresses, key=lambda value: value.version)
    return url._replace(netloc=host, fragment=''), str(address)


@contextmanager
def _open_pinned(url: SplitResult, address: str):
    options = {'timeout': urllib3.Timeout(connect=3, read=3), 'retries': False, 'maxsize': 1}
    if url.scheme == 'https':
        pool = urllib3.HTTPSConnectionPool(
            address, port=443, server_hostname=url.hostname, assert_hostname=url.hostname,
            cert_reqs='CERT_REQUIRED', **options,
        )
    else:
        pool = urllib3.HTTPConnectionPool(address, port=80, **options)
    with pool:
        target = url.path or '/'
        if url.query:
            target += '?' + url.query
        response = pool.urlopen(
            'GET', target, headers={'Host': url.hostname, 'Accept-Encoding': 'identity'},
            assert_same_host=False, redirect=False, preload_content=False, decode_content=False,
        )
        try:
            yield response.status, response.headers, response
        finally:
            response.close()


def fetch_logo(raw_url: str) -> tuple[bytes, str]:
    for hop in range(MAX_REDIRECTS + 1):
        url, address = _validated_target(raw_url)
        with _open_pinned(url, address) as (status, headers, body):
            if status in {301, 302, 303, 307, 308}:
                location = headers.get('Location')
                if not location or hop == MAX_REDIRECTS:
                    raise ValueError('Logo redirect limit exceeded')
                raw_url = urljoin(url.geturl(), location)
                if url.scheme == 'https' and urlsplit(raw_url).scheme != 'https':
                    raise ValueError('Logo redirect lowered transport security')
                continue
            if status != 200 or headers.get('Content-Encoding', 'identity').lower() != 'identity':
                raise ValueError('Logo source did not return an uncompressed image')
            declared = headers.get('Content-Length')
            if declared and (not declared.isascii() or not declared.isdigit()
                             or len(declared) > 8 or int(declared) > MAX_SOURCE_BYTES):
                raise ValueError('Logo source exceeds the byte budget')
            content_type = headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
            if content_type not in MIME_EXTENSIONS and content_type not in ('', 'application/octet-stream'):
                raise ValueError('Logo source did not return an image type')
            content = body.read(MAX_SOURCE_BYTES + 1)
            if not content or len(content) > MAX_SOURCE_BYTES:
                raise ValueError('Logo source violates the byte budget')
            return content, content_type
    raise ValueError('Logo redirect limit exceeded')


def _is_visual_value(value: str) -> bool:
    lower = value.lower()
    if 'url' in lower:
        return bool(re.fullmatch(r'''url\(\s*['"]?''' + LOCAL_REFERENCE + r'''['"]?\s*\)''', value))
    return bool(VISUAL_VALUE.fullmatch(value))


def _validate_css_declarations(value: str) -> None:
    for declaration in value.split(';'):
        if not declaration.strip():
            continue
        prop, delimiter, css_value = declaration.partition(':')
        if not delimiter or prop.strip() not in CSS_PROPERTIES or not _is_visual_value(css_value.strip()):
            raise ValueError('Unsupported logo SVG style')


def _validate_css_rules(value: str) -> None:
    if len(value) > 16_384:
        raise ValueError('SVG styles exceed the logo budget')
    end = 0
    while value[end:].strip():
        match = CSS_RULE.match(value, end)
        if match is None:
            raise ValueError('Only local logo CSS class and ID rules are supported')
        _validate_css_declarations(match[2])
        end = match.end()


def _validate_svg(root: ElementTree.Element) -> None:
    stack = [(root, 1)]
    count = 0
    while stack:
        element, depth = stack.pop()
        count += 1
        name = element.tag.removeprefix('{' + SVG_NS + '}')
        if count > MAX_SVG_ELEMENTS or depth > 30 or name not in SVG_ELEMENTS:
            raise ValueError('Unsupported logo SVG structure')
        if name == 'style':
            _validate_css_rules(element.text or '')
        for attribute, value in list(element.attrib.items()):
            if attribute.startswith(('data-', 'aria-')) or attribute == 'role':
                del element.attrib[attribute]
                continue
            if name == 'style' and attribute == 'type' and value == 'text/css':
                continue
            if attribute == '{' + XLINK_NS + '}href':
                attribute = 'href'
            if attribute not in SVG_ATTRIBUTES or len(value) > 50_000:
                raise ValueError('Unsupported logo SVG attribute')
            if attribute == 'href':
                valid = bool(re.fullmatch(LOCAL_REFERENCE, value))
            elif attribute == 'id':
                valid = bool(re.fullmatch(CSS_ID, value))
            elif attribute == 'style':
                _validate_css_declarations(value)
                valid = True
            else:
                valid = _is_visual_value(value)
            if not valid:
                raise ValueError('Unsupported logo SVG reference or value')
        stack.extend((child, depth + 1) for child in element)


def _dimensions(root: ElementTree.Element) -> tuple[int, int]:
    viewbox = root.get('viewBox')
    if viewbox:
        _, _, width, height = (float(item) for item in re.split(r'[\s,]+', viewbox.strip()))
    else:
        width, height = (float(root.attrib.get(name, '').removesuffix('px')) for name in ('width', 'height'))
    if not (0 < width <= 100_000 and 0 < height <= 100_000) or max(width, height) / min(width, height) > 100:
        raise ValueError('Invalid logo SVG dimensions')
    scale = 1024 / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _block_resource(url: str, resource_type: str) -> bytes:
    raise ValueError('External SVG resources are not allowed')


def rasterize_logo_svg(content: bytes) -> bytes:
    from cairosvg.surface import PNGSurface

    if len(content) > MAX_SOURCE_BYTES:
        raise ValueError('Logo SVG exceeds the byte budget')
    text = content.decode('utf-8-sig')
    if re.search(r'<!DOCTYPE|<!ENTITY|<\?xml-stylesheet', text, re.IGNORECASE):
        raise ValueError('Unsupported logo SVG declaration')
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError('Invalid logo SVG') from exc
    if root.tag not in ('svg', '{' + SVG_NS + '}svg'):
        raise ValueError('Expected an SVG document')
    _validate_svg(root)
    width, height = _dimensions(root)
    return PNGSurface.convert(
        bytestring=ElementTree.tostring(root, encoding='utf-8'),
        output_width=width, output_height=height, unsafe=False, url_fetcher=_block_resource,
    )


def _extension(content: bytes) -> str:
    if content.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if content.startswith(b'\xff\xd8\xff'):
        return '.jpeg'
    if content.startswith(b'BM'):
        return '.bmp'
    if content.startswith(b'RIFF') and content[8:12] == b'WEBP':
        return '.webp'
    if content.removeprefix(b'\xef\xbb\xbf').lstrip().startswith((b'<svg', b'<?xml')):
        return '.svg'
    raise ValueError('Unrecognized logo image format')


def _disable_network(*_args, **_kwargs):
    raise ValueError('Network is unavailable during logo rendering')


def _stage(name: str) -> None:
    print(f'logo-stage={name}', file=sys.stderr, flush=True)


def main() -> None:
    _stage('startup')
    # A killable process contains DNS stalls, slow downloads and native decoders.
    if sys.platform == 'linux':
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    from fastapi import HTTPException

    from app.services.brand_logo_assets import prepare_logo
    from app.services.file_service import _prepare_brand_logo

    _stage('read')
    request = json.loads(sys.stdin.buffer.read(MAX_SOURCE_BYTES * 4 // 3 + 8192))
    if 'upload' in request:
        _stage('decode')
        content = base64.b64decode(request['upload'], validate=True)
        if len(content) > MAX_SOURCE_BYTES:
            raise ValueError('Logo source exceeds the byte budget')
        socket.socket = _disable_network
        socket.create_connection = _disable_network
        socket.getaddrinfo = _disable_network
        _stage('prepare')
        try:
            normalized, extension, prepared = _prepare_brand_logo(content, request['extension'])
        except HTTPException as exc:
            print(json.dumps({'status': exc.status_code, 'error': exc.detail}))
        else:
            _stage('serialize')
            print(json.dumps({
                'normalized': base64.b64encode(normalized).decode(), 'extension': extension,
                'webp': base64.b64encode(prepared.webp).decode(), 'background': prepared.background,
            }))
        return
    if request.get('local_path'):
        path = Path(request['local_path'])
        with path.open('rb') as stream:
            content = stream.read(MAX_SOURCE_BYTES + 1)
    else:
        content, _ = fetch_logo(request['url'])
    if len(content) > MAX_SOURCE_BYTES:
        raise ValueError('Logo source exceeds the byte budget')
    _stage('decode')
    extension = _extension(content)
    socket.socket = _disable_network
    socket.create_connection = _disable_network
    socket.getaddrinfo = _disable_network
    raster = rasterize_logo_svg(content) if extension == '.svg' else content
    _stage('prepare')
    prepared = prepare_logo(raster, '.png' if extension == '.svg' else extension)
    _stage('serialize')
    print(json.dumps({
        'webp': base64.b64encode(prepared.webp).decode(), 'background': prepared.background,
        'source': base64.b64encode(content).decode(),
    }))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # A third-party URL may contain sensitive tokens. Report the type only.
        print(json.dumps({'error_class': type(exc).__name__}))
        sys.exit(1)
