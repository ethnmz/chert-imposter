"""The tile's colours and typeface (facetime.look)."""
from PIL import Image, ImageColor, ImageDraw, ImageFont

from facetime import look, visualizer


def brightness(colour):
    """Relative luminance, 0 (black) to 1 (white)."""
    if isinstance(colour, str):
        colour = ImageColor.getrgb(colour)
    parts = [c / 255 for c in colour[:3]]
    parts = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def contrast(a, b):
    light, dark = sorted((brightness(a), brightness(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_the_typeface_ships_with_the_code_with_its_licence():
    assert look.FONT_FILE.is_file()
    assert "SIL Open Font License" in (look.FONT_FILE.parent / "OFL.txt").read_text()
    face = look.font(40)
    assert isinstance(face, ImageFont.FreeTypeFont) and face.getname()[0] == "Fredoka"
    assert face.size == 40 and look.font(40) is face  # made once per size


def test_the_typeface_is_bold():
    draw = ImageDraw.Draw(Image.new("L", (10, 10)))
    thin = ImageFont.truetype(str(look.FONT_FILE), 80)
    assert draw.textlength("Aditri", font=look.font(80)) > draw.textlength("Aditri", font=thin)


def test_a_missing_font_file_falls_back_to_plain_type(monkeypatch, tmp_path):
    look.font.cache_clear()
    monkeypatch.setattr(look, "FONT_FILE", tmp_path / "gone.ttf")
    try:
        face = look.font(40)
        assert face.size == 40
        ImageDraw.Draw(Image.new("L", (200, 80))).text((0, 0), "Ana", font=face, fill=255)
    finally:
        look.font.cache_clear()


def test_type_can_be_read_on_what_it_sits_on():
    for ink in (look.INK, look.ACCENT, look.SOFT, look.SCORE):
        assert contrast(ink, look.CENTRE) >= 2.8, ink  # on the stage, at its lightest
        assert contrast(ink, look.EDGE) >= 4.0, ink
    assert contrast(look.INK, look.PANEL) >= 7 and contrast(look.ACCENT, look.PANEL) >= 7
    assert contrast(look.FACE, look.BODY) >= 4.5  # the mascot's face on its body


def test_the_mascot_and_its_dots_stand_out_from_the_stage():
    assert contrast(look.BODY, look.EDGE) >= 2 and look.BODY != look.USED != look.IDLE
    middle = visualizer.backdrop().getpixel((visualizer.WIDTH // 2, visualizer.HEIGHT // 2))
    corner = visualizer.backdrop().getpixel((0, 0))
    assert brightness(middle) > brightness(corner)
    assert max(abs(a - b) for a, b in zip(corner, ImageColor.getrgb(look.EDGE))) <= 2
