"""Metadata Git store for sramver v2."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from .cache import REVISIONS_CACHE, TAGS_CACHE, _MISS
from .models import InstanceRevision, ReleaseDescriptor

RELEASE_TAG_PREFIX = "release/"


class GitStoreError(RuntimeError):
    pass


class GitStore:
    def __init__(self, repo: Path | str):
        self.repo = Path(repo).resolve()

    def _git(self, *args: str, check: bool = True, text: bool = True) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        kwargs: dict[str, Any] = {}
        if text:
            kwargs.update({"text": True, "encoding": "utf-8", "errors": "replace"})
        else:
            kwargs.update({"text": False})
        cp = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            env=env,
            **kwargs,
        )
        if check and cp.returncode != 0:
            err = cp.stderr.strip() if text else cp.stderr.decode("utf-8", errors="replace").strip()
            raise GitStoreError(f"git {' '.join(args)} failed: {err or cp.returncode}")
        return cp

    def _ensure_identity(self) -> None:
        for key, default in (("user.name", "sramver"), ("user.email", "sramver@local")):
            cp = self._git("config", "--get", key, check=False)
            if cp.returncode != 0 or not cp.stdout.strip():
                self._git("config", key, default)

    def init(self, spec_text: str) -> str:
        if (self.repo / ".git").exists():
            if self._git("rev-parse", "--verify", "HEAD", check=False).returncode == 0:
                raise GitStoreError(f"repository already has commits: {self.repo}")
        else:
            self.repo.mkdir(parents=True, exist_ok=True)
            self._git("init")
        self._ensure_identity()
        spec_path = self.repo / "sramver.yaml"
        spec_path.write_text(
            spec_text if spec_text.endswith("\n") else spec_text + "\n",
            encoding="utf-8",
            newline="\n",
        )
        gitignore = self.repo / ".gitignore"
        existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
        if ".sramver/" not in existing.splitlines():
            prefix = existing if (not existing or existing.endswith("\n")) else existing + "\n"
            gitignore.write_text(prefix + ".sramver/\n", encoding="utf-8", newline="\n")
        self._git("add", "sramver.yaml", ".gitignore")
        self._git("commit", "-m", "chore: initialize sramver metadata")
        return self.head_commit()

    def head_commit(self) -> str:
        return self._git("rev-parse", "--verify", "HEAD").stdout.strip()

    def _resolve_git_dir(self) -> Optional[Path]:
        dot_git = self.repo / ".git"
        try:
            if dot_git.is_dir():
                return dot_git
            if dot_git.is_file():
                text = dot_git.read_text(encoding="utf-8", errors="replace").strip()
                if text.startswith("gitdir:"):
                    raw = text[len("gitdir:"):].strip()
                    p = Path(raw)
                    return p if p.is_absolute() else (self.repo / p).resolve()
        except OSError:
            return None
        return None

    def resolve_head_fast(self) -> str:
        """Fast read-only HEAD resolution reading .git/HEAD + loose/packed refs directly.

        Falls back to 'git rev-parse --verify HEAD' on reftable, unborn branches,
        corrupt files, or any unexpected layout.
        """
        git_dir = self._resolve_git_dir()
        if git_dir is not None:
            try:
                head_text = (git_dir / "HEAD").read_text(encoding="utf-8", errors="strict").strip()
                if head_text.startswith("ref:"):
                    ref_name = head_text[4:].strip()
                    if ref_name and ".." not in ref_name and not ref_name.startswith("/"):
                        loose = git_dir / ref_name
                        if loose.is_file():
                            sha = loose.read_text(encoding="utf-8", errors="strict").strip()
                            if re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", sha):
                                return sha.lower()
                        packed = git_dir / "packed-refs"
                        if packed.is_file():
                            for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                                if not line or line.startswith("#") or line.startswith("^"):
                                    continue
                                parts = line.split(" ", 1)
                                if len(parts) == 2 and parts[1].strip() == ref_name:
                                    sha = parts[0].strip()
                                    if re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", sha):
                                        return sha.lower()
                elif re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", head_text):
                    return head_text.lower()
            except (OSError, UnicodeDecodeError):
                pass
        return self.head_commit()

    def list_release_tags(self) -> dict[str, str]:
        """Return {release_id: commit_sha} using a single git for-each-ref call (cached per HEAD)."""
        try:
            head = self.resolve_head_fast()
        except GitStoreError:
            head = ""
        cache_key = (str(self.repo), head)
        cached = TAGS_CACHE.get(cache_key)
        if cached is not _MISS:
            return dict(cached)
        cp = self._git(
            "for-each-ref",
            f"refs/tags/{RELEASE_TAG_PREFIX}",
            "--format=%(refname:short)%09%(*objectname)%09%(objectname)",
            check=False,
        )
        mapping: dict[str, str] = {}
        if cp.returncode == 0:
            for line in cp.stdout.splitlines():
                if not line.strip():
                    continue
                parts = line.split("\t")
                if len(parts) < 3:
                    continue
                ref_short, peeled, obj = parts[0], parts[1], parts[2]
                if not ref_short.startswith(RELEASE_TAG_PREFIX):
                    continue
                rel_id = ref_short[len(RELEASE_TAG_PREFIX):]
                mapping[rel_id] = peeled or obj
        if head:
            TAGS_CACHE.put(cache_key, dict(mapping))
        return mapping

    def read_texts_batch(self, specs: list[str] | tuple[str, ...]) -> dict[str, Optional[str]]:
        """Read multiple <commit>:<relpath> blobs in a single git cat-file --batch subprocess."""
        if not specs:
            return {}
        unique_specs = list(dict.fromkeys(specs))
        env = os.environ.copy()
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        proc = subprocess.Popen(
            ["git", "-C", str(self.repo), "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        stdin_bytes = ("\n".join(unique_specs) + "\n").encode("utf-8")
        try:
            stdout, stderr = proc.communicate(stdin_bytes)
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            raise GitStoreError(f"git cat-file --batch failed: {err or proc.returncode}")

        results: dict[str, Optional[str]] = {}
        pos = 0
        n = len(stdout)
        for spec in unique_specs:
            nl = stdout.find(b"\n", pos)
            if nl == -1:
                results[spec] = None
                continue
            header = stdout[pos:nl].decode("utf-8", errors="replace")
            pos = nl + 1
            if header.endswith(" missing") or header.endswith(" ambiguous"):
                results[spec] = None
                continue
            parts = header.split()
            if len(parts) < 3:
                results[spec] = None
                continue
            try:
                size = int(parts[2])
            except ValueError:
                results[spec] = None
                continue
            end = pos + size
            if end > n:
                results[spec] = None
                break
            body = stdout[pos:end]
            pos = end + 1 if end < n and stdout[end : end + 1] == b"\n" else end
            results[spec] = body.decode("utf-8", errors="replace")
        return results

    def read_instance_revisions_batch(
        self, instance: str, commit: str = "HEAD"
    ) -> dict[str, InstanceRevision]:
        """Batch-load all revisions for instance at commit in <=2 git calls (cached)."""
        resolved = self.resolve_head_fast() if commit == "HEAD" else commit
        cache_key = (str(self.repo), resolved, instance)
        cached = REVISIONS_CACHE.get(cache_key)
        if cached is not _MISS:
            return cached
        prefix = f"instances/{instance}/revisions"
        cp = self._git("ls-tree", "-r", "--name-only", resolved, "--", prefix, check=False)
        if cp.returncode != 0 or not cp.stdout.strip():
            REVISIONS_CACHE.put(cache_key, {})
            return {}
        relpaths = [
            line.strip()
            for line in cp.stdout.splitlines()
            if line.strip().endswith(".json")
        ]
        specs = [f"{resolved}:{rp}" for rp in relpaths]
        raw_map = self.read_texts_batch(specs)
        out: dict[str, InstanceRevision] = {}
        for rp, spec in zip(relpaths, specs):
            txt = raw_map.get(spec)
            if not txt:
                continue
            try:
                rev = InstanceRevision.from_dict(json.loads(txt))
                out[rev.revision_id] = rev
            except (ValueError, KeyError, json.JSONDecodeError):
                continue
        REVISIONS_CACHE.put(cache_key, out)
        return out

    def is_clean(self) -> bool:
        return self._git("status", "--porcelain").stdout.strip() == ""

    @staticmethod
    def tag_name(release_id: str) -> str:
        return f"{RELEASE_TAG_PREFIX}{release_id}"

    def _tag_exists_name(self, tag: str) -> bool:
        return self._git("rev-parse", "-q", "--verify", f"refs/tags/{tag}", check=False).returncode == 0

    def tag_exists(self, release_id: str) -> bool:
        return self._tag_exists_name(self.tag_name(release_id))

    def head_release_id(self) -> Optional[str]:
        cp = self._git("tag", "--points-at", "HEAD", "-l", f"{RELEASE_TAG_PREFIX}*")
        tags = sorted(line.strip() for line in cp.stdout.splitlines() if line.strip())
        if not tags:
            return None
        return tags[0][len(RELEASE_TAG_PREFIX):]

    def release_id_at_commit(self, commit: str) -> Optional[str]:
        cp = self._git("tag", "--points-at", commit, "-l", f"{RELEASE_TAG_PREFIX}*")
        tags = sorted(line.strip() for line in cp.stdout.splitlines() if line.strip())
        if not tags:
            return None
        return tags[0][len(RELEASE_TAG_PREFIX):]

    def list_commits(self) -> list[dict[str, Any]]:
        fmt = "%H%x1f%h%x1f%P%x1f%an%x1f%ai%x1f%D%x1f%s"
        cp = self._git(
            "log", "--all", "--topo-order", "--decorate=short", f"--pretty=format:{fmt}"
        )
        rows: list[dict[str, Any]] = []
        for line in cp.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\x1f", 6)
            if len(parts) < 7:
                continue
            hash_, short, parents_raw, author, date, decorate, subject = parts
            refs = [item.strip() for item in decorate.split(",") if item.strip()]
            branches: list[str] = []
            tags: list[str] = []
            for ref in refs:
                if ref.startswith("tag: "):
                    tags.append(ref[len("tag: "):].strip())
                elif ref.startswith("HEAD -> "):
                    branches.append(ref[len("HEAD -> "):].strip())
                elif ref == "HEAD":
                    continue
                else:
                    branches.append(ref)
            rows.append(
                {
                    "hash": hash_,
                    "short": short,
                    "parents": parents_raw.split(),
                    "author": author,
                    "date": date,
                    "refs": refs,
                    "branches": branches,
                    "tags": tags,
                    "subject": subject,
                }
            )
        return rows

    def tag_info(self, release_id: str) -> dict[str, Any]:
        tag = self.tag_name(release_id)
        fmt = (
            "%(objecttype)%09%(taggername)%09%(taggeremail)%09"
            "%(taggerdate:iso8601)%09%(contents:subject)%09%(objectname:short)"
        )
        cp = self._git("for-each-ref", f"refs/tags/{tag}", f"--format={fmt}")
        line = cp.stdout.rstrip("\n")
        if not line.strip():
            raise GitStoreError(f"release tag not found: {tag}")
        parts = line.split("\t", 5)
        if len(parts) < 6:
            raise GitStoreError(f"unexpected git tag output for {tag}")
        (
            object_type,
            tagger_name,
            tagger_email,
            tagger_date,
            subject,
            target_short,
        ) = parts
        return {
            "release_id": release_id,
            "tag": tag,
            "object_type": object_type,
            "tagger_name": tagger_name,
            "tagger_email": tagger_email,
            "tagger_date": tagger_date,
            "subject": subject,
            "target_short": target_short,
        }

    def is_ancestor(self, ancestor: str, descendant: str = "HEAD") -> bool:
        cp = self._git("merge-base", "--is-ancestor", ancestor, descendant, check=False)
        if cp.returncode == 0:
            return True
        if cp.returncode == 1:
            return False
        raise GitStoreError(f"git merge-base failed: {cp.stderr.strip()}")

    def resolve_release(self, ref: str) -> tuple[str, str]:
        tag = ref if ref.startswith(RELEASE_TAG_PREFIX) else self.tag_name(ref)
        if not self._tag_exists_name(tag):
            raise GitStoreError(f"release not found: {ref}")
        release_id = tag[len(RELEASE_TAG_PREFIX):]
        commit = self._git("rev-parse", "--verify", f"{tag}^{{commit}}").stdout.strip()
        return commit, release_id

    def resolve_commit(self, ref: str) -> str:
        return self._git("rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()

    def read_text_at(self, commit: str, relpath: str) -> str:
        return self._git("show", f"{commit}:{relpath}").stdout

    def read_bytes_at(self, commit: str, relpath: str) -> bytes:
        return self._git("show", f"{commit}:{relpath}", text=False).stdout

    def has_any_release_files(self, commit: str) -> bool:
        cp = self._git("ls-tree", "-r", "--name-only", commit, "--", "releases", check=False)
        return cp.returncode == 0 and bool(cp.stdout.strip())

    def read_release(self, commit: str, release_id: str) -> ReleaseDescriptor:
        raw = self.read_text_at(commit, f"releases/{release_id}.json")
        data = json.loads(raw)
        if data.get("release_id") != release_id:
            raise GitStoreError(f"release_id mismatch in releases/{release_id}.json")
        return ReleaseDescriptor.from_dict(data)

    def read_revision(self, instance: str, revision_id: str, commit: str = "HEAD") -> InstanceRevision:
        raw = self.read_text_at(commit, f"instances/{instance}/revisions/{revision_id}.json")
        data = json.loads(raw)
        revision = InstanceRevision.from_dict(data)
        revision.verify_id()
        if revision.instance != instance:
            raise GitStoreError(f"revision instance mismatch for {instance}/{revision_id}")
        return revision

    def commit_release(
        self, files: dict[str, str], release_id: str, message: str
    ) -> tuple[str, str]:
        if not files:
            raise GitStoreError("commit_release requires at least one metadata file")
        tag = self.tag_name(release_id)
        if self._tag_exists_name(tag):
            raise GitStoreError(f"release tag already exists: {tag}")
        if not self.is_clean():
            raise GitStoreError("metadata working tree is not clean")
        for rel in files:
            if (self.repo / rel).exists():
                raise GitStoreError(f"metadata path already exists: {rel}")
        old_head = self.head_commit()
        self._ensure_identity()
        try:
            for rel, content in files.items():
                target = self.repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8", newline="\n")
            self._git("add", "--", *sorted(files))
            self._git("commit", "-m", message)
            new_commit = self.head_commit()
            self._git("tag", "-a", tag, "-m", f"Release {release_id}")
        except Exception as exc:
            if self._tag_exists_name(tag):
                self._git("tag", "-d", tag, check=False)
            self._git("reset", "--hard", old_head, check=False)
            self._git("clean", "-fd", "--", "releases", "instances", check=False)
            raise GitStoreError(f"commit_release failed: {exc}") from exc
        return new_commit, tag

    def write_local_config(self, blob_store: Path | str) -> Path:
        cfg_dir = self.repo / ".sramver"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = cfg_dir / "config.json"
        cfg_path.write_text(
            json.dumps({"blob_store": str(Path(blob_store).resolve())}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return cfg_path

    def read_local_config(self) -> dict[str, Any]:
        cfg_path = self.repo / ".sramver" / "config.json"
        if not cfg_path.is_file():
            return {}
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise GitStoreError("local config must be a JSON object")
        return data
