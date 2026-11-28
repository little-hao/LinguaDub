from linguadub.subtitle_detection import edge_density, parse_pgm


def test_parse_pgm_and_edge_density() -> None:
    width, height = 4, 3
    pixels = bytes([0, 0, 255, 255] * height)
    pgm = f"P5\n{width} {height}\n255\n".encode() + pixels
    parsed_width, parsed_height, parsed_pixels = parse_pgm(pgm)
    assert (parsed_width, parsed_height, parsed_pixels) == (width, height, pixels)
    assert edge_density(width, height, pixels) > 0


def test_flat_frame_has_no_edges() -> None:
    pixels = bytes([128] * 16)
    assert edge_density(4, 4, pixels) == 0

