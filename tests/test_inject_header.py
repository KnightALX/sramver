from sramver.header import parse_header_text, strip_header_text
from scripts.inject_header import inject_into_text, refresh_into_text


def test_refresh_replaces_header_and_preserves_body():
    body = "MACRO m\n  SIZE 1 BY 1 ;\nEND m\n"
    old = inject_into_text(
        body, ".lef", "n1", "2026-01-01 00:00:00",
        version="100a", build_date="2025-12-01",
    )
    new = refresh_into_text(
        old, ".lef", "n2", "2026-06-25 18:38:51",
        version="100e", build_date="2026-06-17",
    )
    parsed = parse_header_text(new)
    assert parsed.info.parsed is True
    assert parsed.info.create_by == "n2"
    assert parsed.info.version == "100e"
    assert parsed.info.build_date == "2026-06-17"
    assert strip_header_text(new, ".lef") == body
    assert strip_header_text(old, ".lef") == body


def test_refresh_lib_without_header_injects_cleanly():
    body = 'library (x) {\n  cell_rise (t) { values ("1.0"); }\n}\n'
    new = refresh_into_text(
        body, ".lib", "n1", "2026-06-25 18:38:51", version="100f"
    )
    parsed = parse_header_text(new)
    assert parsed.info.version == "100f"
    assert "library (x)" in strip_header_text(new, ".lib")
