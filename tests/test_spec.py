from pathlib import Path
import pytest
from sramver.spec import ConfigError, GateSpec, load_spec

ROOT = Path(__file__).resolve().parents[1]


def test_load_sample_project_yaml():
    spec = load_spec(ROOT / "project.yaml")
    assert spec.views["nldm"].extensions == (".lib",)
    assert spec.views["nldm"].corner is True
    assert spec.views["lef"].corner is False
    assert spec.views["gds"].text is False
    assert spec.gates["rel"].required_views == ("avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl")
    assert "sky130_sram_2kbyte_1rw1r_32x512_8" in spec.naming.instances


def test_duplicate_extension_rejected(tmp_path):
    cfg = tmp_path / "bad.yaml"
    cfg.write_text("schema: sramver.project.v2\nviews:\n  lef:\n    extensions: ['.lib']\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="duplicate extension"):
        load_spec(cfg)


def test_invalid_gate_view_rejected(tmp_path):
    cfg = tmp_path / "bad.yaml"
    cfg.write_text(
        "schema: sramver.project.v2\ngates:\n  rel:\n    required_views: ['nope']\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="unknown view"):
        load_spec(cfg)


def test_missing_gate_defaults_to_empty(tmp_path):
    cfg = tmp_path / "min.yaml"
    cfg.write_text("schema: sramver.project.v2\n", encoding="utf-8")
    spec = load_spec(cfg)
    assert spec.gates["rel"] == GateSpec(required_views=(), required_slots={})
    assert spec.views["cdl"].extensions == (".sp", ".cdl")
