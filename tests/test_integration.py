"""Acceptance checks for the six-repository synthetic architecture."""

from dataclasses import replace
import json
import os
import subprocess

import pytest
import yaml

from arction import __version__
from arction.cli import main
from arction.compiler import CompilationError, compile_model
from arction.model import Component, ECU, Signal
from arction.resolution import ResolutionError, Workspace, canonical_json, git
from conftest import git_commit


def model(inputs, sources=None):
    return compile_model(
        inputs.models if sources is None else sources, inputs.schema,
        vehicle=inputs.manifest.vehicle, variant=inputs.manifest.variant,
    )


def mutate(sources, element_id, edit):
    for index, source in enumerate(sources):
        documents = list(yaml.safe_load_all(source.content))
        for document in documents:
            if document["metadata"]["id"] == element_id:
                edit(document, documents)
                data = yaml.safe_dump_all(documents).encode()
                return (*sources[:index], replace(source, content=data), *sources[index + 1:])
    raise AssertionError(f"missing fixture element {element_id}")


def update(**values):
    def edit(document, _documents):
        document["spec"].update(values)
    return edit


def remove(document, documents):
    documents.remove(document)


def repeat_frame(document, documents):
    documents.append({**document, "metadata": {**document["metadata"], "id": "vehicle.duplicate-frame"}})


def test_locked_build_replays_typed_relationships(project, tmp_path):
    workspace, args = project
    resolved = workspace.resolve()
    ir = model(resolved)
    assert {item.kind for item in ir.elements} >= {"ECU", "Network", "Component", "ServiceInterface", "Signal"}
    assert isinstance(ir.by_id("body.door-feature"), Component)
    assert isinstance(ir.by_id("platform.front-zone"), ECU)
    assert isinstance(ir.by_id("vehicle.example-door-status"), Signal)
    serialized = ir.to_dict()
    assert any(edge["source"] == "body.door-feature" and edge["target"] == "adas.motion-status"
               for edge in serialized["relationships"])
    assert serialized["provenance"]["adas.motion-status"]["package"] == "adas"
    assert serialized["provenance"]["body.door-feature"]["package"] == "body"
    assert serialized["provenance"]["vehicle.example-door-status"]["revision"] == resolved.lock["vehicleSources"]["commit"]
    assert set(resolved.lock["packages"]) == {"adas", "body", "platform", "schema"}
    revisions = {item["commit"] for item in resolved.lock["packages"].values()}
    assert len(revisions) == 4
    assert resolved.lock["packages"]["schema"]["files"] == ["models/model.yaml", "schema/model.schema.json"]
    paths = [tmp_path / "first", tmp_path / "second"]
    for path in paths:
        assert main(["build", "--locked", *args, "--out", str(path)]) == 0
    inventories = [
        {item.relative_to(path): item.read_bytes() for item in path.rglob("*") if item.is_file()}
        for path in paths
    ]
    assert inventories[0] == inventories[1]
    assert json.loads((paths[0] / "architecture.ir.json").read_bytes()) == serialized
    subprocess.run([os.sys.executable, "-m", "arction", "validate", *args], check=True)


def test_build_records_selected_toolchain_release(project, tmp_path, monkeypatch):
    _, args = project
    release = f"v{__version__}"
    monkeypatch.setenv("ARCTION_TOOLCHAIN_VERSION", release)
    output = tmp_path / "selected-release"
    assert main(["build", "--locked", *args, "--out", str(output)]) == 0
    provenance = json.loads((output / "build.provenance.json").read_bytes())
    assert provenance["toolchainRelease"] == release
    assert provenance["lockedInputs"]["toolchain"]["version"] == __version__


@pytest.mark.parametrize(("release", "diagnostic"), [
    (__version__, "must use v<major>.<minor>.<hotfix>"),
    ("v999.0.0", f"does not match installed release v{__version__}"),
])
def test_validation_rejects_invalid_toolchain_release(project, monkeypatch, capsys, release, diagnostic):
    _, args = project
    monkeypatch.setenv("ARCTION_TOOLCHAIN_VERSION", release)
    assert main(["validate", *args]) == 1
    assert diagnostic in capsys.readouterr().err


@pytest.mark.parametrize(("content", "rule"), [
    (b"apiVersion: [", "YAML-001"),
    (b"apiVersion: ee-arch/v1\nkind: ECU\nmetadata: {}\nspec: {}\n", "SCHEMA-001"),
])
def test_rejects_bad_yaml_and_schema(project, content, rule):
    workspace, _args = project
    inputs = workspace.resolve()
    sources = (replace(inputs.models[0], content=content), *inputs.models[1:])
    with pytest.raises(CompilationError) as exc:
        model(inputs, sources)
    assert any(item.rule_id == rule and "models/model.yaml" in str(item.source) for item in exc.value.diagnostics)


@pytest.mark.parametrize(("rule", "target", "edit"), [
    ("OWN-001", "shared.uint8", lambda doc, _all: doc["metadata"].update(id="body.uint8", owner="body")),
    ("REF-001", "vehicle.body-deployment", update(ecuRef="platform.absent")),
    ("REF-001", "vehicle.body-deployment", update(ecuRef="platform.body-can")),
    ("NET-001", "platform.front-zone", update(connections=[
        {"networkRef": "platform.vehicle-ethernet", "ipAddress": "192.0.2.10"},
        {"networkRef": "platform.body-can"},
    ])),
    ("NET-002", "platform.vehicle-ethernet", update(vlanId=4095)),
    ("NET-003", "vehicle.example-status-frame", update(canId=2048)),
    ("NET-003", "vehicle.example-status-frame", repeat_frame),
    ("COM-001", "vehicle.door-status-binding", update(serviceId=2306)),
    ("COM-002", "adas.motion-source", update(provides=[])),
    ("COM-003", "vehicle.example-status-counter", update(startBit=0)),
    ("COM-004", "vehicle.motion-status-binding", remove),
    ("DEP-001", "vehicle.body-deployment", remove),
    ("RES-001", "platform.central-hpc", update(cpuCapacityPercent=1)),
    ("RES-002", "platform.front-zone", update(memoryCapacityMiB=1)),
    ("REQ-001", "body.door-status", update(satisfies=[])),
])
def test_semantic_rules_accept_baseline_and_diagnose_faults(project, rule, target, edit):
    workspace, _args = project
    inputs = workspace.resolve()
    assert model(inputs).elements
    sources = mutate(inputs.models, target, edit)
    with pytest.raises(CompilationError) as exc:
        model(inputs, sources)
    matching = [item for item in exc.value.diagnostics if item.rule_id == rule]
    assert matching, str(exc.value)
    assert all(item.element_id and item.source and item.message for item in matching)


@pytest.mark.parametrize(("fault", "diagnostic"), [
    ("missing-commit", "cat-file"),
    ("changed-package-files", "repository or file paths"),
    ("changed-tool", "toolchain version labels"),
    ("changed-manifest", "does not match the manifest"),
    ("changed-model", "differs from the locked source"),
    ("missing-repo", "missing Git repository"),
])
def test_lock_rejects_missing_or_drifted_inputs(project, tmp_path, capsys, fault, diagnostic):
    workspace, args = project
    lock = json.loads(workspace.lock_path.read_bytes())
    if fault == "missing-commit":
        lock["packages"]["adas"]["commit"] = "0" * 40
    elif fault == "changed-package-files":
        lock["packages"]["body"]["files"] = []
    elif fault == "changed-manifest":
        content = workspace.manifest_path.read_text()
        workspace.manifest_path.write_text(content.replace("variant: demo", "variant: other"))
    elif fault == "changed-model":
        with (workspace.vehicle_dir / "models/model.yaml").open("a") as stream:
            stream.write("\n# committed outside the locked inputs\n")
    elif fault == "changed-tool":
        lock["toolchain"]["python"] = "0.0.0"
    else:
        args = [*args, "--workspace", str(tmp_path / "missing-models")]
    if fault != "missing-repo":
        workspace.lock_path.write_text(canonical_json(lock))
        revision = git_commit(workspace.vehicle_dir, "Record stale or invalid input")
        args = [*args, "--vehicle-revision", revision]
    output = tmp_path / "unbuilt"
    assert main(["build", "--locked", *args, "--out", str(output)]) != 0
    assert not output.exists()
    assert diagnostic in capsys.readouterr().err


def test_committed_vehicle_build_never_reads_working_tree(project):
    workspace, args = project
    repo = workspace.vehicle_dir
    commit = git(repo, "rev-parse", "HEAD").decode().strip()
    (repo / "models/model.yaml").write_text("invalid working tree")
    assert main(["validate", *args]) != 0
    assert main(["validate", *args, "--vehicle-revision", commit]) == 0


def test_lock_accepts_a_reformatted_committed_manifest(project):
    workspace, _args = project
    original = workspace.resolve()
    manifest = workspace.manifest_path
    content = yaml.safe_load(manifest.read_text())
    manifest.write_text("# Formatting only\n" + yaml.safe_dump(content))
    git_commit(workspace.vehicle_dir, "Reformat vehicle manifest")
    actual = workspace.resolve()
    assert actual.vehicle_revision != original.vehicle_revision
    assert actual.lock == original.lock
    assert model(actual).to_dict() == model(original).to_dict()


def test_worktree_preview_is_explicit_and_never_uses_the_lock(project):
    workspace, args = project
    workspace.lock_path.unlink()
    vehicle_model = workspace.vehicle_dir / "models/model.yaml"
    vehicle_model.write_bytes(vehicle_model.read_bytes() + b"\n# preview\n")
    assert main(["validate", *args, "--locked"]) == 1
    assert main(["validate", *args, "--worktree"]) == 0
    assert workspace.resolve_worktree().provenance["lockedInputs"] is None
    with pytest.raises(ResolutionError, match="differs from HEAD"):
        workspace.create_lock()


def test_locked_build_uses_old_commits_when_a_manifest_ref_moves(project, tmp_path):
    original, _args = project
    copy = tmp_path / "repositories"
    copy.mkdir()
    for package in original.manifest.packages:
        git(copy, "clone", "--quiet", "--no-hardlinks", "--branch", "main", str(original.root / package.repository))
    adas_package = next(package for package in original.manifest.packages if package.key == "adas")
    adas = copy / adas_package.repository
    (adas / "models/model.yaml").write_text("invalid model on main\n")
    changed = git_commit(adas, "Advance the model ref")
    git(adas, "update-ref", adas_package.ref, changed)
    workspace = Workspace(copy, original.manifest_path, original.lock_path)
    assert model(workspace.resolve()).to_dict() == model(original.resolve()).to_dict()
    assert workspace.create_lock()["packages"]["adas"]["commit"] != original.resolve().lock["packages"]["adas"]["commit"]


def test_git_hook_environment_cannot_redirect_model_lookup(project, monkeypatch):
    workspace, _args = project
    monkeypatch.setenv("GIT_DIR", str(workspace.root / "ee-arch-domain-adas/.git"))
    assert workspace.create_lock()["packages"] == workspace.resolve().lock["packages"]


def test_exact_candidate_set_fails_then_integrates(project, candidate_revisions, tmp_path):
    _workspace, args = project
    incompatible = tmp_path / "incompatible.json"
    incompatible.write_text(canonical_json({"adas": candidate_revisions["adas"]}))
    corrected_set = tmp_path / "corrected.json"
    corrected_set.write_text(canonical_json(candidate_revisions))
    report = tmp_path / "report.json"
    bad_build = tmp_path / "bad-build"
    assert main(["build", *args, "--candidate-set", str(incompatible), "--out", str(bad_build),
                 "--report", str(report)]) == 1
    failure = json.loads(report.read_bytes())
    assert failure["status"] == "failed"
    assert "COM-002" in json.dumps(failure["diagnostics"])
    assert not bad_build.exists()
    baseline = tmp_path / "baseline"
    corrected = tmp_path / "corrected"
    assert main(["build", *args, "--out", str(baseline)]) == 0
    assert main(["build", *args, "--candidate-set", str(corrected_set), "--out", str(corrected)]) == 0
    assert main(["diff", str(baseline / "architecture.ir.json"), str(corrected / "architecture.ir.json"),
                 "--out", str(report)]) == 0
    diff = json.loads(report.read_bytes())
    changes = diff["changes"]
    assert {item["id"] for item in changes} == {"adas.motion-status", "body.door-feature"}
    assert {prop["property"] for item in changes for prop in item["properties"]} >= {"/spec/version", "/spec/requires"}
    assert set(diff["impact"]["potentiallyAffectedIds"]) >= {
        "vehicle.motion-status-binding", "vehicle.body-deployment",
    }
    provenance = json.loads((corrected / "build.provenance.json").read_bytes())
    assert provenance["candidateRevisions"] == candidate_revisions
    assert all(provenance["activePackages"][key]["commit"] == revision
               for key, revision in provenance["candidateRevisions"].items())


def test_semantic_diff_ignores_yaml_formatting(project, tmp_path, capsys):
    workspace, args = project
    baseline, reformatted = tmp_path / "before", tmp_path / "after"
    assert main(["build", *args, "--out", str(baseline)]) == 0
    path = workspace.vehicle_dir / "models/model.yaml"
    path.write_text("# formatting only\n" + yaml.safe_dump_all(list(yaml.safe_load_all(path.read_bytes()))))
    git_commit(workspace.vehicle_dir, "Reformat vehicle source")
    assert main(["lock", *args]) == 0
    git_commit(workspace.vehicle_dir, "Lock reformatted source")
    assert main(["build", *args, "--out", str(reformatted)]) == 0
    capsys.readouterr()
    assert main(["diff", str(baseline / "architecture.ir.json"), str(reformatted / "architecture.ir.json")]) == 0
    diff = json.loads(capsys.readouterr().out)
    assert diff["changes"] == []
    assert diff["impact"]["potentiallyAffectedIds"] == []
