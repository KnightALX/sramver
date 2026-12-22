"""Inject or refresh the standard SRAM Compiler Header Tag in text deliverables."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sramver.header import parse_header_text

STYLE_MAP: Dict[str, str] = {
    ".lef": "#",
    ".cpf": "#",
    ".avm": "#",
    ".v": "//",
    ".sv": "//",
    ".cdl": "*",
    ".sp": "*",
    ".lib": "/*",
}


def format_header(
    style: str,
    create_by: str,
    date: str,
    tool_name: str,
    version: str,
    build_date: str,
    tag: str = "",
) -> str:
    bar = "=" * 78
    if style == "/*":
        lines = [
            f"/*{bar}",
            f" * Create by : {create_by}",
            f" * Date : {date}",
            f" *{bar}",
            f" * Tool Name : {tool_name}",
            f" * Version : {version}",
            f" * Build Date : {build_date}",
            f" * Tag : {tag}",
            f" *{bar}*/",
        ]
    else:
        p = style
        lines = [
            f"{p}{bar}",
            f"{p} Create by : {create_by}",
            f"{p} Date : {date}",
            f"{p}{bar}",
            f"{p} Tool Name : {tool_name}",
            f"{p} Version : {version}",
            f"{p} Build Date : {build_date}",
            f"{p} Tag : {tag}",
            f"{p}{bar}",
        ]
    return "\n".join(lines) + "\n\n"


def inject_into_text(
    text: str,
    ext: str,
    create_by: str,
    date: str,
    tool_name: str = "DemoSRAM Compiler(STD)",
    version: str = "100e",
    build_date: str = "2026-06-17",
    tag: str = "",
) -> str:
    style = STYLE_MAP.get(ext.lower(), "#")
    hdr = format_header(style, create_by, date, tool_name, version, build_date, tag)
    return hdr + text


def refresh_into_text(
    text: str,
    ext: str,
    create_by: str,
    date: str,
    tool_name: str = "DemoSRAM Compiler(STD)",
    version: str = "100e",
    build_date: str = "2026-06-17",
    tag: str = "",
) -> str:
    """Replace an existing parsed header, preserving the body bytes."""
    parsed = parse_header_text(text)
    if parsed.info.parsed:
        lines = text.splitlines(keepends=True)
        body = "".join(lines[parsed.body_start:])
    else:
        body = text
    return inject_into_text(
        body, ext, create_by, date, tool_name, version, build_date, tag
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject/refresh standard SRAM Compiler header tag")
    parser.add_argument("input_file")
    parser.add_argument("-o", "--output", required=True)
    parser.add_argument("--create-by", default="eng00001")
    parser.add_argument("--date", default="2026-06-25 18:38:51")
    parser.add_argument("--tool-name", default="DemoSRAM Compiler(STD)")
    parser.add_argument("--version", default="100e")
    parser.add_argument("--build-date", default="2026-06-17")
    parser.add_argument("--tag", default="")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()

    inp = Path(args.input_file)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    body = inp.read_text(encoding="utf-8", errors="replace")
    ext = out.suffix or inp.suffix
    if args.refresh:
        stamped = refresh_into_text(
            body, ext=ext, create_by=args.create_by, date=args.date,
            tool_name=args.tool_name, version=args.version,
            build_date=args.build_date, tag=args.tag,
        )
    else:
        stamped = inject_into_text(
            body, ext=ext, create_by=args.create_by, date=args.date,
            tool_name=args.tool_name, version=args.version,
            build_date=args.build_date, tag=args.tag,
        )
    out.write_text(stamped, encoding="utf-8")


if __name__ == "__main__":
    main()
