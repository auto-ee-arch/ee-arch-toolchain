"""Read version-tagged model packages and enforce vehicle lockfiles."""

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

FORMAT = "arction/v2"
LOCK_FORMAT = "arction/lock/v2"
RELEASE = re.compile(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
NAME = re.compile(r"[a-z][a-z0-9-]*")
PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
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


def release_version(value: Any, label: str) -> str:
    if not isinstance(value, str) or not RELEASE.fullmatch(value):
        raise ResolutionError(f"{label}: expected a release tag v<major>.<minor>.<hotfix>")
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
    version: str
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
                "version": package.version,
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
        if value["format"] == "arction/v1":
            raise ResolutionError(
                "manifest uses arction/v1. Set format to arction/v2, replace each package ref with a release version, "
                "then regenerate the lockfile with arction lock.",
            )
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
            fields(entry, {"repository", "namespace", "version", "models"}, label, {"schema"})
            schema = path_name(entry["schema"], f"{label}.schema") if "schema" in entry else None
            models = model_paths(entry["models"], f"{label}.models")
            if schema in models:
                raise ResolutionError(f"{label}: schema must be separate from model files")
            packages.append(Package(
                key, match(entry["repository"], NAME, f"{label}.repository"),
                match(entry["namespace"], NAME, f"{label}.namespace"),
                release_version(entry["version"], f"{label}.version"), models, schema,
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


@dataclass(frozen=True)
class Snapshot:
    repo: Path
    label: str
    _object: str

    @classmethod
    def open(cls, repo: Path, label: str) -> Snapshot:
        require_repo(repo)
        ref = "HEAD" if label == "HEAD" else f"refs/tags/{label}"
        try:
            target = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
        except ResolutionError as exc:
            requested = "committed HEAD" if label == "HEAD" else f"release tag {label}"
            raise ResolutionError(f"{repo.name}: cannot read {requested}") from exc
        return cls(repo, label, target)

    def read(self, relative: str) -> bytes:
        try:
            entry = git(self.repo, "ls-tree", self._object, "--", relative)
            if entry.startswith((b"100644 blob ", b"100755 blob ")):
                return git(self.repo, "cat-file", "blob", f"{self._object}:{relative}")
        except ResolutionError as exc:
            raise ResolutionError(f"{self.repo.name}@{self.label}: cannot read {relative}") from exc
        raise ResolutionError(f"{self.repo.name}@{self.label}: missing regular file {relative}")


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
    vehicle_version: str | None
    active_packages: dict
    toolchain_release: str | None = None
    candidate_head: str | None = None

    @property
    def provenance(self) -> dict:
        record = {
            "format": FORMAT,
            "mode": "locked" if self.lock is not None else "worktree",
            "vehicle": self.manifest.vehicle,
            "variant": self.manifest.variant,
            "vehicleVersion": self.vehicle_version,
            "lockedInputs": self.lock,
            "candidateVersions": self.candidates,
            "activePackages": self.active_packages,
        }
        if self.toolchain_release is not None:
            record["toolchainRelease"] = self.toolchain_release
        if self.candidate_head is not None:
            record["candidateHead"] = self.candidate_head
        return record


class Workspace:
    def __init__(self, workspace: Path, manifest: Path, lock: Path, vehicle_version: str | None = None):
        self.root = workspace.resolve()
        self.manifest_path = manifest.absolute()
        self.lock_path = lock.absolute()
        self.vehicle_dir = self.manifest_path.parent.resolve()
        self.vehicle_version = None if vehicle_version is None else release_version(vehicle_version, "vehicle version")
        self.manifest_name = path_name(self.manifest_path.name, "manifest path")
        self.toolchain_release = toolchain_release()

    @property
    def manifest(self) -> Manifest:
        if self.vehicle_version is None:
            content = working_file(self.vehicle_dir, self.manifest_name)
        else:
            content = self._vehicle_snapshot().read(self.manifest_name)
        return Manifest.read(content)

    def _vehicle_snapshot(self) -> Snapshot:
        return Snapshot.open(self.vehicle_dir, self.vehicle_version or "HEAD")

    def _vehicle_lock_name(self) -> str:
        if self.lock_path.parent.resolve() != self.vehicle_dir:
            raise ResolutionError("the lockfile must be in the same directory as the vehicle manifest")
        return path_name(self.lock_path.name, "lockfile path")

    def _committed_vehicle_file(self, snapshot: Snapshot, relative: str) -> bytes:
        content = snapshot.read(relative)
        if self.vehicle_version is None and working_file(self.vehicle_dir, relative) != content:
            raise ResolutionError(f"vehicle file {relative} differs from HEAD; commit the change or use --worktree")
        return content

    def package_repo(self, package: Package) -> Path:
        repo = (self.root / package.repository).resolve()
        if not repo.is_relative_to(self.root) or repo == self.root:
            raise ResolutionError(f"{repo}: repository must be in the workspace")
        return repo

    def read_package(self, package: Package, label: str | None) -> tuple[tuple[InputFile, ...], bytes | None, dict]:
        repo = self.package_repo(package)
        snapshot = Snapshot.open(repo, label) if label is not None else None

        def read(path: str) -> bytes:
            return working_file(repo, path) if snapshot is None else snapshot.read(path)

        revision = label or "working-tree"
        models = tuple(
            InputFile(package.key, package.namespace, relative, revision, read(relative))
            for relative in package.models
        )
        schema = None if package.schema is None else read(package.schema)
        record = {
            "repository": package.repository,
            "version": revision,
            "files": sorted((*package.models, package.schema)) if package.schema is not None else list(package.models),
        }
        return models, schema, record

    def create_lock(self) -> dict:
        self._vehicle_lock_name()
        vehicle_snapshot = self._vehicle_snapshot()
        manifest = Manifest.read(self._committed_vehicle_file(vehicle_snapshot, self.manifest_name))
        for relative in manifest.models:
            self._committed_vehicle_file(vehicle_snapshot, relative)
        packages = {}
        for package in manifest.packages:
            _, _, packages[package.key] = self.read_package(package, package.version)
        return {
            "format": LOCK_FORMAT,
            "manifest": manifest.to_dict(),
            "toolchain": tool_identity(),
            "vehicleSources": {"files": list(manifest.models)},
            "packages": packages,
        }

    def resolve(self, candidates: dict[str, str] | None = None, *, candidate_head: str | None = None) -> Resolved:
        vehicle_snapshot = self._vehicle_snapshot()
        manifest = Manifest.read(self._committed_vehicle_file(vehicle_snapshot, self.manifest_name))
        lock = parse_config(
            self._committed_vehicle_file(vehicle_snapshot, self._vehicle_lock_name()), "lockfile",
        )
        fields(lock, {"format", "manifest", "toolchain", "vehicleSources", "packages"}, "lockfile")
        if lock["format"] == "arction/lock/v1":
            raise ResolutionError(
                "lockfile uses arction/lock/v1. Run arction lock with the arction/v2 manifest "
                "and commit the resulting lockfile.",
            )
        if lock["format"] != LOCK_FORMAT or lock["manifest"] != manifest.to_dict():
            raise ResolutionError("lockfile does not match the manifest; run arction lock")
        if lock["toolchain"] != tool_identity():
            raise ResolutionError("toolchain version labels differ from the lockfile")

        vehicle_sources = lock["vehicleSources"]
        fields(vehicle_sources, {"files"}, "lockfile.vehicleSources")
        if vehicle_sources["files"] != list(manifest.models):
            raise ResolutionError("vehicle model paths differ from the lockfile; run arction lock")
        sources = [
            InputFile(
                "vehicle", manifest.namespace, relative, vehicle_snapshot.label,
                self._committed_vehicle_file(vehicle_snapshot, relative),
            )
            for relative in manifest.models
        ]
        candidates = {
            key: release_version(label, "candidate version") for key, label in (candidates or {}).items()
        }
        keys = {package.key for package in manifest.packages}
        overrides = dict(candidates)
        if candidate_head is not None:
            if candidate_head in overrides:
                raise ResolutionError(f"candidate package {candidate_head} already selects a release tag")
            overrides[candidate_head] = "HEAD"
        unknown = overrides.keys() - keys
        if unknown:
            raise ResolutionError(f"unknown candidate packages {sorted(unknown)}")
        fields(lock["packages"], keys, "lockfile.packages")
        schema = None
        active_packages = {}
        for package in manifest.packages:
            expected = lock["packages"][package.key]
            fields(expected, {"repository", "version", "files"}, f"lockfile.packages.{package.key}")
            models, package_schema, record = self.read_package(package, package.version)
            if expected != record:
                raise ResolutionError(f"locked package {package.key} does not match the repository, version or file paths")
            if package.key in overrides:
                models, package_schema, record = self.read_package(package, overrides[package.key])
            active_packages[package.key] = record
            sources.extend(models)
            if package_schema is not None:
                schema = package_schema
        assert schema is not None  # The manifest requires exactly one schema provider.
        return Resolved(
            manifest, schema, tuple(sources), lock, candidates, vehicle_snapshot.label, active_packages,
            self.toolchain_release, candidate_head,
        )

    def resolve_worktree(self) -> Resolved:
        if self.vehicle_version is not None:
            raise ResolutionError("worktree mode cannot select a vehicle release tag")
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
