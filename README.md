# Arction toolchain

Compile, validate, compare and generate artifacts for the synthetic Arction vehicle. Keep the six repositories as siblings and run these commands from the toolchain repository.

```sh
BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker compose build arction
docker compose run --rm arction validate --worktree
docker compose run --rm arction build --locked --vehicle-version v0.2.0
docker compose run --rm --entrypoint python arction -m pytest /opt/arction/tests -p no:cacheprovider
```

| Command | Purpose |
| --- | --- |
| `arction lock` | Validate the package release tags in the manifest and record them alongside tool versions. |
| `arction validate` | Validate a locked baseline or exact candidate set. |
| `arction build --locked` | Generate canonical IR, artifacts and input provenance. Use a new or empty output directory. |
| `arction diff BEFORE AFTER` | Report changes by element and property, plus potentially affected elements. |

`build` and `validate` accept `--candidate PACKAGE=VERSION`, `--candidate-set PATH`, and `--report PATH`. Use `--worktree` to preview current source edits or `--vehicle-version v0.2.0` to read the manifest, vehicle models and lockfile from that release tag.

Vehicle, package and toolchain releases use exact `v<major>.<minor>.<hotfix>` tags. For release reproduction, check out toolchain `v0.2.0` and set `ARCTION_TOOLCHAIN_VERSION=v0.2.0` to record the release in build provenance. The selected toolchain, Python and library versions must match the vehicle lock. Replaying the historical `v0.1.0` baseline also requires the original Git history referenced by its v1 lockfile.

See the [vehicle quickstart](../ee-arch-vehicel-model1/README.md), [compiler and rules](docs/compiler.md), [artifact profiles](docs/artifact-profiles.md), and [GitHub Actions setup](docs/github-actions.md).
