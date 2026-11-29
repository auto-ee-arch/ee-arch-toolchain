from pathlib import Path

import pytest
import yaml

from arction.cli import main
from arction.resolution import Manifest, Workspace, git


VEHICLE_REPO = "ee-arch-vehicel-model1"
MANIFEST_FILE = "vehicle.manifest.yaml"
LOCK_FILE = "vehicle.lock.json"


def git_commit(repo, message):
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Arction Test", "-c", "user.email=arction@example.invalid", "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD").decode().strip()


def copy_files(source, target, paths):
    for relative in paths:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((source / relative).read_bytes())


@pytest.fixture(scope="session")
def fixture_root():
    working_directory = Path.cwd()
    if (working_directory / VEHICLE_REPO / MANIFEST_FILE).is_file():
        return working_directory
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def model_repositories(fixture_root, tmp_path_factory):
    root = tmp_path_factory.mktemp("model-repositories")
    manifest = Manifest.read((fixture_root / VEHICLE_REPO / MANIFEST_FILE).read_bytes())
    for package in manifest.packages:
        paths = package.models
        if package.schema is not None:
            paths = (*paths, package.schema)
        repo = root / package.repository
        copy_files(fixture_root / package.repository, repo, paths)
        git(repo, "init", "-b", "main")
        commit = git_commit(repo, f"Synthetic {package.key} baseline")
        git(repo, "update-ref", package.ref, commit)
    return root


@pytest.fixture()
def project(fixture_root, model_repositories, tmp_path):
    vehicle = tmp_path / VEHICLE_REPO
    manifest = vehicle / MANIFEST_FILE
    lockfile = vehicle / LOCK_FILE
    source = fixture_root / VEHICLE_REPO
    parsed = Manifest.read((source / MANIFEST_FILE).read_bytes())
    copy_files(source, vehicle, (MANIFEST_FILE, *parsed.models))
    git(vehicle, "init", "-b", "main")
    git_commit(vehicle, "Synthetic vehicle source")
    args = ["--workspace", str(model_repositories), "--manifest", str(manifest)]
    assert main(["lock", *args]) == 0
    git_commit(vehicle, "Lock synthetic vehicle source")
    return Workspace(model_repositories, manifest, lockfile), args


@pytest.fixture(scope="session")
def candidate_revisions(model_repositories):
    versions = {}
    for package in ("adas", "body"):
        repo = model_repositories / f"ee-arch-domain-{package}"
        git(repo, "switch", "-c", "candidate-v2")
        path = repo / "models/model.yaml"
        documents = list(yaml.safe_load_all(path.read_bytes()))
        if package == "adas":
            service = next(doc for doc in documents if doc["metadata"]["id"] == "adas.motion-status")
            service["spec"]["version"] = "2.0.0"
        else:
            component = next(doc for doc in documents if doc["metadata"]["id"] == "body.door-feature")
            requirement = next(spec for spec in component["spec"]["requires"] if spec["serviceRef"] == "adas.motion-status")
            requirement["version"] = "2.0.0"
        path.write_text(yaml.safe_dump_all(documents), encoding="utf-8")
        versions[package] = git_commit(repo, f"Advance {package} motion status contract to v2")
        git(repo, "switch", "main")
    return versions
