"""Git and Git-LFS repository helpers."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

GITATTRIBUTES_CONTENT = """# SRAM Compiler Deliverables - Git LFS & Header-Stripped Diff Config
# Large binary / multi-corner characterization files tracked by Git LFS
*.gds filter=lfs diff=lfs merge=lfs -text
*.db filter=lfs diff=lfs merge=lfs -text
*.lib filter=lfs diff=lfs merge=lfs -text

# Text deliverables with automatic header-tag stripping in git diff
*.v diff=sram_strip_header
*.lef diff=sram_strip_header
*.cdl diff=sram_strip_header
*.cpf diff=sram_strip_header
*.avm diff=sram_strip_header
"""

LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"


def run_git(
    repo_dir: Path,
    args: List[str],
    check: bool = True,
    text: bool = True,
    input_data: Optional[bytes] = None,
) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", str(repo_dir)] + args
    return subprocess.run(
        cmd,
        check=check,
        capture_output=True,
        text=text,
        input=input_data,
    )


def init_repo(repo_dir: Path, pkg_root: Optional[Path] = None) -> Dict[str, str]:
    """Initialize a Git + Git-LFS repository configured for SRAM deliverables."""
    repo_dir = repo_dir.resolve()
    repo_dir.mkdir(parents=True, exist_ok=True)

    run_git(repo_dir, ["init", "-b", "main"])
    run_git(repo_dir, ["config", "user.name", "SRAM Compiler Bot"])
    run_git(repo_dir, ["config", "user.email", "sramver@eda.local"])

    lfs_res = run_git(repo_dir, ["lfs", "install", "--local"])

    gitattrs = repo_dir / ".gitattributes"
    gitattrs.write_text(GITATTRIBUTES_CONTENT, encoding="utf-8")

    if pkg_root is None:
        pkg_root = Path(__file__).resolve().parent.parent
    if os.name == "nt":
        # Windows: git invokes textconv through sh, which strips backslashes from
        # "D:\..." paths. Use a .py launcher plus forward-slash paths instead.
        textconv_script = repo_dir / ".git" / "sramver-textconv.py"
        script_body = (
            "import sys\n"
            f"sys.path.insert(0, {str(pkg_root)!r})\n"
            "from sramver.header import textconv_file\n"
            "sys.stdout.buffer.write(textconv_file(sys.argv[1]).encode('utf-8'))\n"
        )
        textconv_script.write_text(script_body, encoding="utf-8")
        textconv_cmd = f'"{Path(sys.executable).as_posix()}" "{textconv_script.as_posix()}"'
    else:
        textconv_script = repo_dir / ".git" / "sramver-textconv.sh"
        script_body = (
            "#!/usr/bin/env bash\n"
            f'export PYTHONPATH="{pkg_root}"\n'
            f'exec "{sys.executable}" -m sramver textconv "$1"\n'
        )
        textconv_script.write_text(script_body, encoding="utf-8")
        textconv_script.chmod(textconv_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        textconv_cmd = str(textconv_script)

    run_git(repo_dir, ["config", "diff.sram_strip_header.textconv", textconv_cmd])
    run_git(repo_dir, ["config", "diff.sram_strip_header.cachetextconv", "false"])

    run_git(repo_dir, ["add", ".gitattributes"])
    run_git(repo_dir, ["commit", "-m", "chore: initialize sramver git-lfs repo and textconv diff rules"])

    return {
        "repo_dir": str(repo_dir),
        "lfs_status": lfs_res.stdout.strip(),
        "textconv_script": str(textconv_script),
    }


def read_blob_at_rev(repo_dir: Path, rev: str, rel_path: str) -> bytes:
    """Read file bytes at a given git revision, transparently smudging Git LFS pointers."""
    res = run_git(repo_dir, ["show", f"{rev}:{rel_path}"], text=False)
    data: bytes = res.stdout
    if data.startswith(LFS_POINTER_PREFIX):
        smudge = run_git(repo_dir, ["lfs", "smudge"], text=False, input_data=data)
        return smudge.stdout
    return data


def read_text_at_rev(repo_dir: Path, rev: str, rel_path: str) -> str:
    return read_blob_at_rev(repo_dir, rev, rel_path).decode("utf-8", errors="replace")


def file_exists_at_rev(repo_dir: Path, rev: str, rel_path: str) -> bool:
    res = run_git(repo_dir, ["cat-file", "-e", f"{rev}:{rel_path}"], check=False)
    return res.returncode == 0


def current_branch(repo_dir: Path) -> str:
    res = run_git(repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    return res.stdout.strip()


def commit_and_tag(repo_dir: Path, message: str, tag_name: str) -> str:
    run_git(repo_dir, ["add", "-A"])
    run_git(repo_dir, ["commit", "-m", message])
    run_git(repo_dir, ["tag", "-f", tag_name])
    sha = run_git(repo_dir, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    return sha


def list_all_commits(repo_dir: Path) -> List[Dict[str, str]]:
    """Return commit topology across all branches and tags."""
    fmt = "%H|%h|%P|%D|%ai|%s"
    res = run_git(repo_dir, ["log", "--all", "--topo-order", f"--pretty=format:{fmt}"])
    commits = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("|", 5)
        commits.append({
            "sha": parts[0],
            "short_sha": parts[1],
            "parents": parts[2].split() if parts[2] else [],
            "refs": parts[3],
            "date": parts[4],
            "subject": parts[5],
        })
    return commits


def get_lfs_files(repo_dir: Path, rev: str = "HEAD") -> List[str]:
    res = run_git(repo_dir, ["lfs", "ls-files", "-l", rev], check=False)
    return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
