from pathlib import Path
from sramver.header import FileAnalysis, analyze_file, parse_header_text, strip_header_text

HASH_HEADER = """#==============================================================================
# Create by : eng00001
# Date : 2026-06-25 18:38:51
#==============================================================================
# Tool Name : DemoSRAM Compiler(STD)
# Version : 100e
# Build Date : 2026-06-17
# Tag :
#==============================================================================
MACRO sky130_test
"""

LIB_HEADER = """/*==============================================================================
 * Create by : eng00001
 * Date : 2026-06-25 18:38:51
 *==============================================================================
 * Tool Name : DemoSRAM Compiler(STD)
 * Version : 100e
 * Build Date : 2026-06-17
 * Tag :
 *=============================================================================*/
library (sky130_test) {
  date : "2026-06-17";
  cell (sky130_test) {
    area : 1.0;
  }
}
"""


def test_parse_hash_header_fields_and_body_start():
    parsed = parse_header_text(HASH_HEADER)
    assert parsed.info.parsed
    assert parsed.info.create_by == "eng00001"
    assert parsed.info.tool_name == "DemoSRAM Compiler(STD)"
    assert parsed.info.version == "100e"
    assert parsed.info.build_date == "2026-06-17"
    assert parsed.info.tag is None
    assert parsed.warnings == ["missing_header_fields:tag"]
    body = HASH_HEADER.splitlines()[parsed.body_start]
    assert body == "MACRO sky130_test"


def test_parse_lib_header_strips_date_and_comments(tmp_path):
    f = tmp_path / "macro1_TT_1p8V_25C.lib"
    f.write_text(LIB_HEADER, encoding="utf-8")
    result = analyze_file(f, ext=".lib", is_binary=False)
    assert result.header.parsed
    assert result.header.version == "100e"
    canonical = strip_header_text(LIB_HEADER, ".lib")
    assert "==============================================================================" not in canonical
    assert "date :" not in canonical
    assert canonical.startswith("library (sky130_test)")
    assert result.raw_sha256 != result.canonical_sha256


def test_header_refresh_preserves_canonical_hash(tmp_path):
    lib_v1 = LIB_HEADER
    lib_v2 = LIB_HEADER.replace("2026-06-25 18:38:51", "2026-07-01 09:00:00").replace("Version : 100e", "Version : 101a")
    assert strip_header_text(lib_v1, ".lib") == strip_header_text(lib_v2, ".lib")


def test_crlf_and_lf_have_same_canonical(tmp_path):
    lf = tmp_path / "a.lef"
    crlf = tmp_path / "b.lef"
    lf.write_text(HASH_HEADER, encoding="utf-8", newline="\n")
    crlf.write_text(HASH_HEADER, encoding="utf-8", newline="\r\n")
    a = analyze_file(lf, ext=".lef")
    b = analyze_file(crlf, ext=".lef")
    assert a.raw_sha256 != b.raw_sha256
    assert a.canonical_sha256 == b.canonical_sha256


def test_missing_header_is_warning_not_error(tmp_path):
    f = tmp_path / "plain.lef"
    f.write_text("MACRO plain\nEND plain\n", encoding="utf-8", newline="\n")
    result = analyze_file(f, ext=".lef")
    assert not result.header.parsed
    assert result.warnings == ["header_missing"]
    assert result.raw_sha256 == result.canonical_sha256
    assert strip_header_text("MACRO plain\n", ".lef") == "MACRO plain\n"


def test_lib_cell_level_date_and_comments_are_not_stripped():
    text = """/* header */
/*====*/
/* Version : 100e */
/*====*/
library (m) {
  date : "2026-06-17";
  cell (m) {
    date : "2025-01-01";
    area : 1.0;
  }
}
"""
    canonical = strip_header_text(text, ".lib")
    assert 'date : "2026-06-17";' not in canonical
    assert 'date : "2025-01-01";' in canonical


def test_bom_header_is_parsed_and_stripped():
    text = "\ufeff" + HASH_HEADER
    parsed = parse_header_text(text)
    assert parsed.info.parsed and parsed.info.version == "100e"
    assert strip_header_text(text, ".lef") == strip_header_text(HASH_HEADER, ".lef")


def test_binary_file_has_no_header(tmp_path):
    f = tmp_path / "macro1.gds"
    f.write_bytes(b"\x00\x06\x00\x02binary")
    result = analyze_file(f, ext=".gds", is_binary=True)
    assert not result.header.parsed
    assert result.raw_sha256 == result.canonical_sha256
    assert result.warnings == []
