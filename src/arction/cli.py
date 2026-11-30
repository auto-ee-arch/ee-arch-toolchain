"""Resolve, validate and review architecture models."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import __version__
from .artifacts import ArtifactError, generate_artifacts
from .compiler import CompilationError, compile_model
from .diff import semantic_diff
from .model import ArchitectureIR
from .resolution import NAME, ResolutionError, Workspace, canonical_json, match, parse_config, release_version


VEHICLE_MANIFEST = Path("ee-arch-vehicel-model1/vehicle.manifest.yaml")


def write_json(path: Path, value: object) -> None:
    content = canonical_json(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            temporary.chmod(0o644)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def candidate_versions(args: argparse.Namespace) -> dict[str, str]:
    entries = {}
    if args.candidate_set is not None:
        entries = parse_config(args.candidate_set.read_bytes(), str(args.candidate_set))
    for candidate in args.candidate:
        key, sep, release = candidate.partition("=")
        if not sep or key in entries:
            raise ResolutionError(f"candidate {candidate!r}: expected a unique PACKAGE=VERSION")
        entries[key] = release
    return {
        match(key, NAME, "candidate package"): release_version(release, f"candidate {key} version")
        for key, release in sorted(entries.items())
    }


def save_build(out: Path, ir: ArchitectureIR, provenance: dict) -> None:
    out = out.absolute()
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".arction-", dir=out.parent) as directory:
        stage = Path(directory) / "build"
        stage.mkdir()
        generate_artifacts(ir, stage)
        write_json(stage / "architecture.ir.json", ir.to_dict())
        outputs = sorted(path.relative_to(stage).as_posix() for path in stage.rglob("*") if path.is_file())
        write_json(stage / "build.provenance.json", {**provenance, "outputs": outputs})
        try:
            stage.rename(out)
        except OSError as exc:
            if out.exists() or out.is_symlink():
                raise ArtifactError(f"build output {out} must be a new or empty directory") from exc
            raise


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="arction", description=__doc__)
    result.add_argument("--version", action="version", version=__version__)
    commands = result.add_subparsers(dest="command", required=True)
    descriptions = {
        "lock": "Verify the manifest's release tags and write the lockfile",
        "validate": "Validate a vehicle baseline, candidate set or working model",
        "build": "Compile a model and generate artifacts",
    }
    for command, description in descriptions.items():
        sub = commands.add_parser(command, help=description)
        sub.add_argument("--workspace", type=Path, default=Path.cwd(), help="directory containing the model repositories")
        sub.add_argument("--manifest", type=Path, help=f"defaults to {VEHICLE_MANIFEST} in the workspace")
        sub.add_argument("--lockfile", type=Path, help="defaults to vehicle.lock.json beside the manifest")
        if command != "lock":
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--locked", action="store_true", help="enforce the lockfile (the default)")
            mode.add_argument("--worktree", action="store_true", help="preview the current working model files")
            sub.add_argument("--vehicle-version", help="read vehicle inputs from an exact release tag such as v0.2.0")
            sub.add_argument("--candidate", action="append", default=[], metavar="PACKAGE=VERSION")
            sub.add_argument("--candidate-set", type=Path, help="JSON or YAML mapping of package keys to release tags")
            sub.add_argument("--candidate-head", help=argparse.SUPPRESS)
            sub.add_argument("--report", type=Path, help="write a machine-readable validation report")
        if command == "build":
            sub.add_argument("--out", type=Path, help="new or empty output directory (defaults to build beside the manifest)")
    diff = commands.add_parser("diff", help="Compare serialized Architecture IR files and identify affected elements")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    diff.add_argument("--out", type=Path)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    report_path = getattr(args, "report", None)
    report = {"status": "passed", "diagnostics": []}
    try:
        if args.command == "diff":
            before = json.loads(args.before.read_text(encoding="utf-8"))
            after = json.loads(args.after.read_text(encoding="utf-8"))
            result = semantic_diff(before, after)
            if args.out is None:
                sys.stdout.write(canonical_json(result))
            else:
                write_json(args.out, result)
            return 0

        manifest = args.manifest or args.workspace / VEHICLE_MANIFEST
        lockfile = args.lockfile or manifest.with_name("vehicle.lock.json")
        if args.command == "build":
            output = args.out or manifest.parent / "build"
            if report_path is not None and report_path.resolve().is_relative_to(output.resolve()):
                report_path = None
                raise ArtifactError("the validation report must be outside the build output directory")
        workspace = Workspace(args.workspace, manifest, lockfile, getattr(args, "vehicle_version", None))
        if args.command == "lock":
            write_json(lockfile, workspace.create_lock())
            print(f"Wrote {lockfile}")
            return 0

        candidates = candidate_versions(args)
        if args.worktree and (args.vehicle_version or args.candidate_head or candidates or args.candidate_set is not None):
            raise ResolutionError("--worktree cannot be combined with a vehicle version or candidate selection")
        report["mode"] = "worktree" if args.worktree else "locked"
        report["candidateVersions"] = candidates
        report["vehicleVersion"] = args.vehicle_version
        if args.candidate_head is not None:
            report["candidateHead"] = args.candidate_head
        resolved = workspace.resolve_worktree() if args.worktree else workspace.resolve(
            candidates, candidate_head=args.candidate_head,
        )
        report["vehicleVersion"] = resolved.vehicle_version
        report["activePackages"] = resolved.active_packages
        ir = compile_model(
            resolved.models, resolved.schema, vehicle=resolved.manifest.vehicle, variant=resolved.manifest.variant,
        )
        if args.command == "build":
            save_build(output, ir, resolved.provenance)
            print(f"Built {ir.vehicle}/{ir.variant} ({len(ir.elements)} elements) in {output}")
        else:
            print(f"Validated {ir.vehicle}/{ir.variant} ({len(ir.elements)} elements)")
    except CompilationError as exc:
        report = {**report, "status": "failed", "diagnostics": [item.to_dict() for item in exc.diagnostics]}
        print(exc, file=sys.stderr)
    except (ResolutionError, ArtifactError, OSError, ValueError) as exc:
        report = {**report, "status": "failed", "diagnostics": [{"message": str(exc)}]}
        print(f"arction: {exc}", file=sys.stderr)
    if report_path is not None:
        try:
            write_json(report_path, report)
        except OSError as exc:
            print(f"arction: could not write validation report: {exc}", file=sys.stderr)
            return 1
    return 0 if report["status"] == "passed" else 1
