"""Read model packages from exact Git objects and enforce vehicle lockfiles."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path, PurePosixPath
import json
import os
import platform
import re
import subprocess
from typing import Any

import yaml

from . import __version__

FORMAT = "arction/v1"
LOCK_FORMAT = "arction/lock/v1"
RELEASE = re.compile(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
COMMIT = re.compile(r"[0-9a-f]{40}")
NAME = re.compile(r"[a-z][a-z0-9-]*")
PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
REF = re.compile(r"refs/(heads|tags)/[A-Za-z0-9][A-Za-z0-9./_-]*")
GIT_REPOSITORY_ENV = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE", "GIT_INDEX_FILE",
    "GIT_INTERNAL_SUPER_PREFIX", "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
    "GIT_QUARANTINE_PATH", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_WORK_TREE",
}


class ResolutionError(ValueError):
    """An input could not be loaded or does not match the lockfile."""


class ConfigLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("aliases are not allowed")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in mapping:
                raise yaml.YAMLError(f"expected a unique string key at {key_node.start_mark}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def parse_config(data: bytes, label: str) -> dict:
    try:
        value = yaml.load(data.decode("utf-8"), Loader=ConfigLoader)
    except (UnicodeError, yaml.YAMLError, RecursionError) as exc:
        raise ResolutionError(f"{label}: {exc}") from exc
    if not isinstance(value, dict):
        raise ResolutionError(f"{label}: expected a mapping")
    return value


def fields(value: Any, required: set[str], label: str, optional: set[str] | None = None) -> None:
    if not isinstance(value, dict):
        raise ResolutionError(f"{label}: expected a mapping")
    missing = required - value.keys()
    extra = value.keys() - required - (optional or set())
    if missing or extra:
        raise ResolutionError(f"{label}: missing fields {sorted(missing)}, unexpected fields {sorted(extra)}")


def match(value: Any, pattern: re.Pattern, label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ResolutionError(f"{label}: invalid value {value!r}")
    return value


def path_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not all(PART.fullmatch(part) for part in value.split("/")):
        raise ResolutionError(f"{label}: expected a relative file path without traversal")
    return value


def model_paths(value: Any, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ResolutionError(f"{label}: expected a nonempty list of model paths")
    paths = [path_name(path, label) for path in value]
    if len(set(paths)) != len(paths) or any(PurePosixPath(path).suffix not in {".yaml", ".yml"} for path in paths):
        raise ResolutionError(f"{label}: expected unique YAML paths")
    return tuple(sorted(paths))


@dataclass(frozen=True)
class Package:
    key: str
    repository: str
    namespace: str
    ref: str
    models: tuple[str, ...]
    schema: str | None = None


@dataclass(frozen=True)
class Manifest:
    vehicle: str
    variant: str
    namespace: str
    models: tuple[str, ...]
    packages: tuple[Package, ...]

    def to_dict(self) -> dict:
        packages = {}
        for package in self.packages:
            entry = {
                "repository": package.repository,
                "namespace": package.namespace,
                "ref": package.ref,
                "models": list(package.models),
            }
            if package.schema is not None:
                entry["schema"] = package.schema
            packages[package.key] = entry
        return {
            "format": FORMAT,
            "vehicle": self.vehicle,
            "variant": self.variant,
            "vehicleModels": {"namespace": self.namespace, "models": list(self.models)},
            "packages": packages,
        }

    @classmethod
    def read(cls, data: bytes) -> Manifest:
        value = parse_config(data, "manifest")
        fields(value, {"format", "vehicle", "variant", "vehicleModels", "packages"}, "manifest")
        if value["format"] != FORMAT:
            raise ResolutionError(f"manifest.format: expected {FORMAT}")
        local = value["vehicleModels"]
        fields(local, {"namespace", "models"}, "manifest.vehicleModels")
        namespace = match(local["namespace"], NAME, "manifest.vehicleModels.namespace")
        entries = value["packages"]
        if not isinstance(entries, dict) or not entries or "vehicle" in entries:
            raise ResolutionError("manifest.packages: expected at least one non-vehicle package")
        packages = []
        for key, entry in sorted(entries.items()):
            label = f"manifest.packages.{key}"
            match(key, NAME, label)
            fields(entry, {"repository", "namespace", "ref", "models"}, label, {"schema"})
            schema = path_name(entry["schema"], f"{label}.schema") if "schema" in entry else None
            models = model_paths(entry["models"], f"{label}.models")
            if schema in models:
                raise ResolutionError(f"{label}: schema must be separate from model files")
            packages.append(Package(
                key, match(entry["repository"], NAME, f"{label}.repository"),
                match(entry["namespace"], NAME, f"{label}.namespace"),
                match(entry["ref"], REF, f"{label}.ref"), models, schema,
            ))
        if sum(package.schema is not None for package in packages) != 1:
            raise ResolutionError("manifest.packages: exactly one package must declare a schema")
        if len({namespace, *(package.namespace for package in packages)}) != len(packages) + 1:
            raise ResolutionError("manifest.packages: namespaces must be unique")
        if len({package.repository for package in packages}) != len(packages):
            raise ResolutionError("manifest.packages: repository names must be unique")
        return cls(
            match(value["vehicle"], NAME, "manifest.vehicle"),
            match(value["variant"], NAME, "manifest.variant"),
            namespace, model_paths(local["models"], "manifest.vehicleModels.models"),
            tuple(packages),
        )


def git(repo: Path, *args: str) -> bytes:
    # Calls from a Git hook may inherit variables that otherwise override -C.
    env = {key: value for key, value in os.environ.items() if key not in GIT_REPOSITORY_ENV}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0")
    try:
        return subprocess.run(
            ["git", "-c", f"safe.directory={repo}", "-C", str(repo), *args],
            check=True, capture_output=True, env=env,
        ).stdout
    except FileNotFoundError as exc:
        raise ResolutionError("Git is required to read model repositories") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip()
        raise ResolutionError(f"{repo.name}: git {' '.join(args)} failed: {detail}") from exc


def require_repo(repo: Path) -> None:
    if not (repo / ".git").exists() and not ((repo / "HEAD").is_file() and (repo / "objects").is_dir()):
        raise ResolutionError(f"missing Git repository {repo}")


def require_commit(repo: Path, commit: str) -> str:
    match(commit, COMMIT, f"{repo.name} commit")
    if git(repo, "cat-file", "-t", commit) != b"commit\n":
        raise ResolutionError(f"{repo.name}: {commit} is not a commit")
    return commit


def git_file(repo: Path, commit: str, relative: str) -> bytes:
    entry = git(repo, "ls-tree", commit, "--", relative)
    if not entry.startswith((b"100644 blob ", b"100755 blob ")):
        raise ResolutionError(f"{repo.name}@{commit}: missing regular file {relative}")
    return git(repo, "cat-file", "blob", f"{commit}:{relative}")


def working_file(root: Path, relative: str) -> bytes:
    path = root / path_name(relative, "source path")
    if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
        raise ResolutionError(f"{path}: expected a regular file in the repository")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ResolutionError(f"{path}: {exc.strerror}") from exc


def tool_identity() -> dict:
    return {
        "version": __version__,
        "python": platform.python_version(),
        "libraries": {
            name: version(name) for name in (
                "attrs", "jsonschema", "jsonschema-specifications", "PyYAML", "referencing", "rpds-py",
                "typing-extensions",
            )
        },
    }


def toolchain_release() -> str | None:
    label = os.environ.get("ARCTION_TOOLCHAIN_VERSION")
    if not label:
        return None
    if not RELEASE.fullmatch(label):
        raise ResolutionError("ARCTION_TOOLCHAIN_VERSION must use v<major>.<minor>.<hotfix>")
    expected = f"v{__version__}"
    if label != expected:
        raise ResolutionError(f"ARCTION_TOOLCHAIN_VERSION {label} does not match installed release {expected}")
    return label


@dataclass(frozen=True)
class InputFile:
    package: str
    namespace: str
    path: str
    revision: str
    content: bytes


@dataclass(frozen=True)
class Resolved:
    manifest: Manifest
    schema: bytes
    models: tuple[InputFile, ...]
    lock: dict | None
    candidates: dict[str, str]
    vehicle_revision: str | None
    active_packages: dict
    toolchain_release: str | None = None

    @property
    def provenance(self) -> dict:
        record = {
            "format": FORMAT,
            "mode": "locked" if self.lock is not None else "worktree",
            "vehicle": self.manifest.vehicle,
            "variant": self.manifest.variant,
            "vehicleRevision": self.vehicle_revision,
            "lockedInputs": self.lock,
            "candidateRevisions": self.candidates,
            "activePackages": self.active_packages,
        }
        if self.toolchain_release is not None:
            record["toolchainRelease"] = self.toolchain_release
        return record


class Workspace:
    def __init__(self, workspace: Path, manifest: Path, lock: Path, vehicle_revision: str | None = None):
        self.root = workspace.resolve()
        self.manifest_path = manifest.absolute()
        self.lock_path = lock.absolute()
        self.vehicle_dir = self.manifest_path.parent.resolve()
        self.vehicle_revision = vehicle_revision
        self.manifest_name = path_name(self.manifest_path.name, "manifest path")
        self.toolchain_release = toolchain_release()

    @property
    def manifest(self) -> Manifest:
        if self.vehicle_revision is None:
            content = working_file(self.vehicle_dir, self.manifest_name)
        else:
            content = git_file(self.vehicle_dir, self._vehicle_commit(), self.manifest_name)
        return Manifest.read(content)

    def _vehicle_commit(self) -> str:
        require_repo(self.vehicle_dir)
        if self.vehicle_revision is not None:
            return require_commit(self.vehicle_dir, self.vehicle_revision)
        return git(self.vehicle_dir, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()

    def _vehicle_lock_name(self) -> str:
        if self.lock_path.parent.resolve() != self.vehicle_dir:
            raise ResolutionError("the lockfile must be in the same directory as the vehicle manifest")
        return path_name(self.lock_path.name, "lockfile path")

    def _committed_vehicle_file(self, commit: str, relative: str) -> bytes:
        content = git_file(self.vehicle_dir, commit, relative)
        if self.vehicle_revision is None and working_file(self.vehicle_dir, relative) != content:
            raise ResolutionError(f"vehicle file {relative} differs from HEAD; commit the change or use --worktree")
        return content

    def package_repo(self, package: Package) -> Path:
        repo = (self.root / package.repository).resolve()
        if not repo.is_relative_to(self.root) or repo == self.root:
            raise ResolutionError(f"{repo}: repository must be in the workspace")
        return repo

    def read_package(self, package: Package, commit: str | None) -> tuple[tuple[InputFile, ...], bytes | None, dict]:
        repo = self.package_repo(package)
        record = {"repository": package.repository, "files": list(package.models)}
        if commit is not None:
            require_repo(repo)
            require_commit(repo, commit)
            record["commit"] = commit

        def read(path: str) -> bytes:
            if commit is None:
                return working_file(repo, path)
            return git_file(repo, commit, path)

        revision = commit or "working-tree"
        models = tuple(
            InputFile(package.key, package.namespace, relative, revision, read(relative))
            for relative in package.models
        )
        schema = None
        if package.schema is not None:
            schema = read(package.schema)
            record["files"].append(package.schema)
            record["files"].sort()
        return models, schema, record

    def create_lock(self) -> dict:
        self._vehicle_lock_name()
        vehicle_commit = self._vehicle_commit()
        manifest = Manifest.read(self._committed_vehicle_file(vehicle_commit, self.manifest_name))
        for relative in manifest.models:
            self._committed_vehicle_file(vehicle_commit, relative)
        packages = {}
        for package in manifest.packages:
            repo = self.package_repo(package)
            require_repo(repo)
            commit = git(repo, "rev-parse", "--verify", f"{package.ref}^{{commit}}").decode().strip()
            _, _, packages[package.key] = self.read_package(package, commit)
        return {
            "format": LOCK_FORMAT,
            "manifest": manifest.to_dict(),
            "toolchain": tool_identity(),
            "vehicleSources": {"commit": vehicle_commit, "files": list(manifest.models)},
            "packages": packages,
        }

    def resolve(self, candidates: dict[str, str] | None = None) -> Resolved:
        vehicle_commit = self._vehicle_commit()
        manifest = Manifest.read(self._committed_vehicle_file(vehicle_commit, self.manifest_name))
        lock = parse_config(
            self._committed_vehicle_file(vehicle_commit, self._vehicle_lock_name()), "lockfile",
        )
        fields(lock, {"format", "manifest", "toolchain", "vehicleSources", "packages"}, "lockfile")
        if lock["format"] != LOCK_FORMAT or lock["manifest"] != manifest.to_dict():
            raise ResolutionError("lockfile does not match the manifest; run arction lock")
        if lock["toolchain"] != tool_identity():
            raise ResolutionError("toolchain version labels differ from the lockfile")

        vehicle_sources = lock["vehicleSources"]
        fields(vehicle_sources, {"commit", "files"}, "lockfile.vehicleSources")
        if vehicle_sources["files"] != list(manifest.models):
            raise ResolutionError("vehicle model paths differ from the lockfile; run arction lock")
        pinned_commit = require_commit(self.vehicle_dir, vehicle_sources["commit"])
        pinned_manifest = Manifest.read(git_file(self.vehicle_dir, pinned_commit, self.manifest_name))
        if pinned_manifest != manifest:
            raise ResolutionError("locked vehicle source commit does not match the manifest")
        sources = []
        for relative in manifest.models:
            content = self._committed_vehicle_file(vehicle_commit, relative)
            pinned_content = git_file(self.vehicle_dir, pinned_commit, relative)
            if content != pinned_content:
                raise ResolutionError(f"vehicle model {relative} differs from the locked source; run arction lock")
            sources.append(InputFile("vehicle", manifest.namespace, relative, pinned_commit, pinned_content))

        candidates = dict(candidates or {})
        keys = {package.key for package in manifest.packages}
        unknown = candidates.keys() - keys
        if unknown:
            raise ResolutionError(f"unknown candidate packages {sorted(unknown)}")
        fields(lock["packages"], keys, "lockfile.packages")
        schema = None
        active_packages = {}
        for package in manifest.packages:
            expected = lock["packages"][package.key]
            fields(expected, {"repository", "commit", "files"}, f"lockfile.packages.{package.key}")
            commit = match(expected["commit"], COMMIT, f"locked {package.key} commit")
            models, package_schema, record = self.read_package(package, commit)
            if expected != record:
                raise ResolutionError(f"locked package {package.key} does not match the repository or file paths")
            if package.key in candidates:
                commit = match(candidates[package.key], COMMIT, f"candidate {package.key} commit")
                models, package_schema, record = self.read_package(package, commit)
            active_packages[package.key] = record
            sources.extend(models)
            if package_schema is not None:
                schema = package_schema
        assert schema is not None  # The manifest requires exactly one schema provider.
        return Resolved(
            manifest, schema, tuple(sources), lock, candidates, vehicle_commit, active_packages, self.toolchain_release,
        )

    def resolve_worktree(self) -> Resolved:
        if self.vehicle_revision is not None:
            raise ResolutionError("worktree mode cannot select an exact vehicle revision")
        manifest = self.manifest
        sources = [
            InputFile("vehicle", manifest.namespace, relative, "working-tree", working_file(self.vehicle_dir, relative))
            for relative in manifest.models
        ]
        schema = None
        active_packages = {}
        for package in manifest.packages:
            models, package_schema, record = self.read_package(package, None)
            active_packages[package.key] = record
            sources.extend(models)
            if package_schema is not None:
                schema = package_schema
        assert schema is not None
        return Resolved(manifest, schema, tuple(sources), None, {}, None, active_packages, self.toolchain_release)
