from io import BytesIO

from PIL import Image, ImageDraw

from app.services import brand_logo_assets as assets
from app.services.brand_logo_assets import prepare_logo, read_logo_display, save_logo_display


def encode(image):
    stream = BytesIO()
    image.save(stream, 'PNG')
    return stream.getvalue()


def test_white_logo_remains_white_and_gets_a_dark_background():
    source = Image.new('RGBA', (120, 80))
    ImageDraw.Draw(source).rectangle((30, 30, 89, 49), fill='white')
    prepared = prepare_logo(encode(source), '.png')
    with Image.open(BytesIO(prepared.webp)) as image:
        assert image.size == (60, 20)
        assert image.convert('RGBA').getpixel((30, 10)) == (255, 255, 255, 255)
    assert prepared.background == '#202329'


def test_opaque_border_crop_retains_interior_white_detail():
    source = Image.new('RGB', (100, 100), 'white')
    draw = ImageDraw.Draw(source)
    draw.rectangle((30, 40, 69, 59), fill='#202329')
    draw.rectangle((44, 44, 55, 55), fill='white')
    prepared = prepare_logo(encode(source), '.png')
    with Image.open(BytesIO(prepared.webp)) as image:
        assert image.size == (40, 20)
        assert image.convert('RGB').getpixel((20, 10)) == (255, 255, 255)
    assert prepared.background == '#ffffff'


def test_opaque_exterior_crop_preserves_an_internal_alpha_channel():
    source = Image.new('RGBA', (100, 100), 'white')
    draw = ImageDraw.Draw(source)
    draw.rectangle((30, 40, 69, 59), fill='#202329')
    draw.rectangle((44, 44, 55, 55), fill=(255, 255, 255, 80))
    prepared = prepare_logo(encode(source), '.png')
    with Image.open(BytesIO(prepared.webp)) as image:
        assert image.size == (40, 20)
        assert image.convert('RGBA').getpixel((20, 10)) == (255, 255, 255, 80)


def test_transparent_padding_crop_preserves_a_colored_badge():
    source = Image.new('RGBA', (100, 100))
    draw = ImageDraw.Draw(source)
    draw.rectangle((30, 40, 69, 59), fill='#2040ba')
    draw.rectangle((44, 44, 55, 55), fill='white')
    prepared = prepare_logo(encode(source), '.png')
    with Image.open(BytesIO(prepared.webp)) as image:
        assert image.size == (40, 20)
        assert image.convert('RGBA').getpixel((0, 0)) == (32, 64, 186, 255)


def test_cache_is_read_only_and_tied_to_current_source(tmp_path):
    source_url = '/uploads/brand_logos/logo.png'
    original = tmp_path / 'brand_logos' / 'logo.png'
    original.parent.mkdir()
    original.write_bytes(encode(Image.new('RGB', (40, 20), 'black')))
    assert read_logo_display(source_url, root=tmp_path) is None
    prepared = prepare_logo(original.read_bytes(), '.png')
    displayed = save_logo_display(source_url, prepared, root=tmp_path)
    assert displayed is not None
    assert read_logo_display(source_url, root=tmp_path) == displayed
    assert read_logo_display('https://example.com/other.png', root=tmp_path) is None
    original.write_bytes(encode(Image.new('RGB', (55, 25), 'white')))
    assert read_logo_display(source_url, root=tmp_path) is None


def test_saved_original_survives_algorithm_and_local_stat_changes(tmp_path, monkeypatch):
    source_url = '/uploads/brand_logos/logo.png'
    original = tmp_path / 'brand_logos' / 'logo.png'
    original.parent.mkdir()
    raw = encode(Image.new('RGB', (40, 20), 'black'))
    original.write_bytes(raw)
    save_logo_display(source_url, prepare_logo(raw, '.png'), root=tmp_path, original=raw)
    monkeypatch.setattr(assets, 'VERSION', 'next')
    original.write_bytes(encode(Image.new('RGB', (41, 20), 'black')))
    assert read_logo_display(source_url, root=tmp_path) is None
    assert assets.retained_logo_path(source_url, tmp_path).read_bytes() == raw


def test_jpeg_white_card_keeps_a_white_background():
    # Compression leaves the card's corners a few levels apart; the card is
    # still the logo's own canvas, so it must not land on a dark plate.
    source = Image.new('RGB', (200, 200), 'white')
    ImageDraw.Draw(source).ellipse((50, 50, 149, 149), fill='#2a4d9b')
    source.putpixel((0, 0), (253, 254, 255))
    source.putpixel((199, 199), (250, 252, 251))
    stream = BytesIO()
    source.save(stream, 'JPEG', quality=80)
    prepared = prepare_logo(stream.getvalue(), '.jpg')
    with Image.open(BytesIO(prepared.webp)) as image:
        assert max(image.size) < 120
    assert prepared.background != assets.DARK_BACKGROUND
    assert int(prepared.background[1:3], 16) > 240


def test_translucent_white_card_keeps_a_white_background():
    source = Image.new('RGBA', (160, 80), (255, 255, 255, 229))
    ImageDraw.Draw(source).rectangle((20, 20, 139, 59), fill='#3a6fb0')
    prepared = prepare_logo(encode(source), '.png')
    assert prepared.background == '#ffffff'


def test_knockout_lettering_does_not_get_a_background_of_its_plate_colour():
    # A black plate with see-through letters and soft (translucent) corners:
    # on a black background the letters would vanish.
    source = Image.new('RGBA', (220, 80), (3, 2, 2, 255))
    ImageDraw.Draw(source).rectangle((40, 25, 179, 54), fill=(0, 0, 0, 0))
    for corner in ((0, 0), (219, 0), (0, 79), (219, 79)):
        source.putpixel(corner, (3, 2, 2, 221))
    prepared = prepare_logo(encode(source), '.png')
    assert prepared.background == assets.LIGHT_BACKGROUND
