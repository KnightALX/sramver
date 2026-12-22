from pathlib import Path
import pytest
from sramver.collector import CollectedFile, CollectionError, collect_drop
from sramver.models import HeaderInfo
from sramver.naming import NamingError, identify_files, load_drop_instances
from sramver.spec import load_spec

ROOT = Path(__file__).resolve().parents[1]


def make_spec(tmp_path, instances=(), strip=(), exclude=()):
    cfg = tmp_path / "project.yaml"
    lines = ["schema: sramver.project.v2", "naming:", "  instances:"]
    lines += [f"    - {x}" for x in instances] if instances else ["    []"]
    lines.append("  corner_strip_suffixes:")
    lines += [f"    - {x}" for x in strip] if strip else ["    []"]
    lines.append("  exclude_globs:")
    lines += [f"    - {x}" for x in exclude] if exclude else ["    []"]
    cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return load_spec(cfg)


def cf(filename, view, rel=None):
    return CollectedFile(
        abs_path=Path(filename), filename=filename, source_rel_path=rel or filename,
        view=view, raw_sha256="a" * 64, canonical_sha256="a" * 64, size=1,
        header=HeaderInfo(parsed=True), warnings=(),
    )


def test_collect_drop_maps_extensions_and_excludes(tmp_path):
    spec = load_spec(ROOT / "project.yaml")
    drop = tmp_path / "drop"
    for rel, content in {
        "lef/macro1.lef": "MACRO macro1\n",
        "lib/macro1_TT_1p8V_25C.lib": "/* header */\nlibrary(x){}\n",
        "verilog/macro1.v": "module macro1; endmodule\n",
        "cdl/macro1.sp": ".SUBCKT macro1 a b\n.ENDS\n",
        "gds/macro1.gds": b"\x00\x06\x00\x02gds",
        "functional_stim.sp": ".SUBCKT stim\n.ENDS\n",
        "macro1.lvs.sp": ".SUBCKT lvs\n.ENDS\n",
        "lib/macro1_analytical.lib": "library(x){}\n",
    }.items():
        p = drop / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    files = collect_drop(drop, spec)
    by_name = {f.filename: f for f in files}
    assert set(by_name) == {"macro1.lef", "macro1_TT_1p8V_25C.lib", "macro1.v", "macro1.sp", "macro1.gds"}
    assert by_name["macro1.lef"].view == "lef"
    assert by_name["macro1.v"].view == "verilog"
    assert by_name["macro1.sp"].view == "cdl"
    assert by_name["macro1.gds"].raw_sha256 == by_name["macro1.gds"].canonical_sha256
    assert not by_name["macro1.gds"].header.parsed


def test_collect_drop_rejects_unknown_extension_and_skips_instances_yaml(tmp_path):
    spec = load_spec(ROOT / "project.yaml")
    drop = tmp_path / "drop"
    drop.mkdir()
    (drop / "instances.yaml").write_text("instances: [macro1]\n", encoding="utf-8")
    assert collect_drop(drop, spec) == []
    (drop / "unknown.xyz").write_text("x", encoding="utf-8")
    with pytest.raises(CollectionError, match="unknown.xyz"):
        collect_drop(drop, spec)


def test_known_instance_longest_prefix_and_corner(tmp_path):
    spec = make_spec(tmp_path, instances=("macro1", "macro1_long"))
    files = [
        cf("macro1_long_TT_1p8V_25C.lib", "nldm"),
        cf("macro1_SS_1p8V_25C.lib", "nldm"),
        cf("macro1.lef", "lef"),
        cf("macro1.lib", "nldm"),
    ]
    out = {x.file.filename: x.identification for x in identify_files(files, spec)}
    assert out["macro1_long_TT_1p8V_25C.lib"] == out["macro1_long_TT_1p8V_25C.lib"].__class__(
        method="registry", instance="macro1_long", corner="TT_1p8V_25C"
    )
    assert out["macro1_SS_1p8V_25C.lib"].instance == "macro1"
    assert out["macro1_SS_1p8V_25C.lib"].corner == "SS_1p8V_25C"
    assert out["macro1.lef"].instance == "macro1" and out["macro1.lef"].corner == "-"
    assert out["macro1.lib"].instance == "macro1" and out["macro1.lib"].corner == "-"


def test_inferred_instance_and_corner_without_registry(tmp_path):
    spec = make_spec(tmp_path)
    files = [cf("newmacro_tt_1p0v_25c.lib", "nldm"), cf("newmacro.lef", "lef")]
    out = {x.file.filename: x.identification for x in identify_files(files, spec)}
    assert out["newmacro_tt_1p0v_25c.lib"].method == "inferred"
    assert out["newmacro_tt_1p0v_25c.lib"].instance == "newmacro"
    assert out["newmacro_tt_1p0v_25c.lib"].corner == "tt_1p0v_25c"
    assert out["newmacro.lef"].instance == "newmacro" and out["newmacro.lef"].corner == "-"


def test_delivery_directory_is_not_silently_taken_as_instance(tmp_path):
    spec = make_spec(tmp_path)
    files = [cf("r1_newmac_TT_1p8V_25C.lib", "nldm", rel="r1/r1_newmac_TT_1p8V_25C.lib")]
    out = identify_files(files, spec)
    ident = out[0].identification
    assert ident.instance == "r1_newmac"
    assert ident.corner == "TT_1p8V_25C"
    assert ident.method == "inferred"


def test_trailing_underscore_stem_is_not_silently_accepted(tmp_path):
    spec = make_spec(tmp_path, instances=("foo",))
    with pytest.raises(NamingError, match="cannot identify"):
        identify_files([cf("foo_.lib", "nldm")], spec)


def test_ambiguous_inferred_corner_raises(tmp_path):
    spec = make_spec(tmp_path)
    files = [cf("newmacro_tt_ss_25c.lib", "nldm")]
    with pytest.raises(NamingError, match="ambiguous"):
        identify_files(files, spec)


def test_variant_suffix_requires_strip_config(tmp_path):
    spec = make_spec(tmp_path, instances=("macro1",))
    with pytest.raises(NamingError, match="variant suffix"):
        identify_files([cf("macro1_tt_25c_pruned.lib", "nldm")], spec)
    spec2 = make_spec(tmp_path, instances=("macro1",), strip=("_pruned",))
    out = identify_files([cf("macro1_tt_25c_pruned.lib", "nldm")], spec2)
    assert out[0].identification.corner == "tt_25c"


def test_lvs_sp_and_dot_stem_not_silently_absorbed(tmp_path):
    spec = make_spec(tmp_path, instances=("macro1",))
    with pytest.raises(NamingError, match="cannot identify"):
        identify_files([cf("macro1.lvs.sp", "cdl")], spec)


def test_load_drop_instances(tmp_path):
    drop = tmp_path / "drop"
    drop.mkdir()
    (drop / "instances.yaml").write_text("instances:\n  - macroA\n  - macroB\n", encoding="utf-8")
    assert load_drop_instances(drop) == ["macroA", "macroB"]
    (drop / "instances.yaml").write_text("- macroC\n", encoding="utf-8")
    assert load_drop_instances(drop) == ["macroC"]
