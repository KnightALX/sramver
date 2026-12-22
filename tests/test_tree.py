import json
import subprocess
from scripts.openram_fixture import PRIMARY, SECONDARY
from sramver.store import GitStore
from sramver.tree import build_instance_lineage, build_tree, format_ascii, layout_dag
from tests._repo_fixture import build_demo_repo


def test_layout_dag_linear_branch_merge_octopus():
    linear = layout_dag([
        {"hash": "a", "parents": ["b"], "branches": ["main"], "tags": []},
        {"hash": "b", "parents": [], "branches": [], "tags": []},
    ])
    assert [r["rail"] for r in linear] == ["●", "●"]
    assert [r["lane"] for r in linear] == [0, 0]
    forked = layout_dag([
        {"hash": "c3", "parents": ["c2"], "branches": [], "tags": []},
        {"hash": "b2", "parents": ["c1"], "branches": [], "tags": []},
        {"hash": "c2", "parents": ["c1"], "branches": ["main"], "tags": []},
        {"hash": "c1", "parents": [], "branches": [], "tags": []},
    ])
    assert [r["rail"] for r in forked] == ["●", "│ ●", "●─┤", "  ●"]
    assert forked[1]["lane"] == 1 and forked[3]["lane"] == 1
    octo = layout_dag([
        {"hash": "m", "parents": ["a", "b", "c"], "branches": [], "tags": []},
        {"hash": "a", "parents": [], "branches": [], "tags": []},
        {"hash": "b", "parents": [], "branches": [], "tags": []},
        {"hash": "c", "parents": [], "branches": [], "tags": []},
    ])
    assert octo[0]["rail"] == "●─┬─╮"
    assert [r["lane"] for r in octo] == [0, 0, 1, 2]

    # A connector crossing an active intermediate lane must render a crossing
    # (┼), not erase that lane's vertical rail.
    crossing = layout_dag([
        {"hash": "x", "parents": ["m"], "branches": [], "tags": []},
        {"hash": "m", "parents": ["a", "b"], "branches": [], "tags": []},
        {"hash": "c", "parents": ["r"], "branches": [], "tags": []},
        {"hash": "a", "parents": ["r"], "branches": [], "tags": []},
        {"hash": "b", "parents": ["r"], "branches": [], "tags": []},
        {"hash": "r", "parents": [], "branches": [], "tags": []},
    ])
    assert crossing[3]["rail"] == "●─┼─┤"
    assert crossing[4]["rail"].startswith("  ●─┤")


def test_build_tree_and_ascii_with_custA(tmp_path):
    env = build_demo_repo(tmp_path, custA=True)
    store = GitStore(env.repo)
    data = build_tree(store)
    assert "custA" in data["branches"]
    rel_ids = {r["release_id"] for r in data["releases"]}
    assert {"R1", "R2", "R3", "R4", "R3-custA"} <= rel_ids
    cust = [c for c in data["commits"] if c.get("release_id") == "R3-custA"][0]["release"]
    assert cust["gate_passed"] is True
    assert cust["changed_instances"] == 1 and cust["changed_slots"] == 1
    assert cust["maturity_counts"] == {"pre": 1, "rel": 1}
    assert cust["instances"][PRIMARY]["maturity"] == "rel"
    assert cust["instances"][SECONDARY]["maturity"] == "pre"
    r2 = [c for c in data["commits"] if c.get("release_id") == "R2"][0]["release"]
    assert r2["changed_slots"] == 2 and r2["gate_passed"] is True
    text = format_ascii(data)
    assert "release/R3-custA" in text and "custA" in text and "gate=PASS" in text
    assert "release/R1" in text and ("[master]" in text or "[main]" in text)
    lineage = build_instance_lineage(store, PRIMARY, cust["instances"][PRIMARY]["revision_id"], commit=cust_commit(store, data, "R3-custA"))
    assert lineage[-1]["release_id"] == "R3-custA" and lineage[-1]["maturity"] == "rel"
    assert len(lineage) >= 2 and all("slot_change_count" in x for x in lineage)


def cust_commit(store, data, rel_id):
    return [c for c in data["commits"] if c.get("release_id") == rel_id][0]["hash"]


def test_store_tag_info_and_release_at_commit(tmp_path):
    env = build_demo_repo(tmp_path)
    store = GitStore(env.repo)
    commit, _ = store.resolve_release("R2")
    assert store.release_id_at_commit(commit) == "R2"
    info = store.tag_info("R2")
    assert info["object_type"] == "tag"
    assert info["tagger_name"]
    assert info["subject"] == "Release R2"
    assert info["tag"] == "release/R2"
    commits = store.list_commits()
    assert len(commits) >= 5
    assert all({"hash", "short", "parents", "branches", "tags", "subject"} <= set(c) for c in commits)


def test_build_tree_tolerates_corrupt_release_and_revision(tmp_path):
    env = build_demo_repo(tmp_path)
    store = GitStore(env.repo)

    def git(*args):
        subprocess.run(
            ["git", "-C", str(env.repo), "-c", "user.name=test",
             "-c", "user.email=t@example.com", *args],
            capture_output=True, text=True, check=True,
        )

    (env.repo / "releases").mkdir(exist_ok=True)
    (env.repo / "releases" / "BAD.json").write_text("{not json", encoding="utf-8", newline="\n")
    git("add", "releases/BAD.json")
    git("commit", "-m", "corrupt release")
    git("tag", "-a", "release/BAD", "-m", "bad")

    commit_r2, _ = store.resolve_release("R2")
    desc = store.read_release(commit_r2, "R2").to_dict()
    desc["release_id"] = "R10"
    desc["instances"][PRIMARY] = "0" * 12
    (env.repo / "releases" / "R10.json").write_text(
        json.dumps(desc, indent=2), encoding="utf-8", newline="\n"
    )
    git("add", "releases/R10.json")
    git("commit", "-m", "broken revision pointer")
    git("tag", "-a", "release/R10", "-m", "R10")

    data = build_tree(store)
    rows = {c["release_id"]: c for c in data["commits"] if c.get("release_id")}
    assert "error" in rows["BAD"]["release"]
    assert "error" in rows["R10"]["release"]["instances"][PRIMARY]
    assert rows["R10"]["release"]["instances"][SECONDARY]["revision_id"]
    text = format_ascii(data)
    assert "release/BAD" in text and "release/R10" in text
