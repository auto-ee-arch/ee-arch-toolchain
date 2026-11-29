# Arction toolchain

Compile, validate, compare and generate artifacts for the synthetic Arction vehicle. Keep the six repositories as siblings and run these commands from the toolchain repository.

```sh
BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker compose build arction
docker compose run --rm arction validate --worktree
docker compose run --rm arction build --locked
docker compose run --rm --entrypoint python arction -m pytest /opt/arction/tests -p no:cacheprovider
```

| Command | Purpose |
| --- | --- |
| `arction lock` | Resolve manifest references to exact Git revisions and record tool versions. |
| `arction validate` | Validate a locked baseline or exact candidate set. |
| `arction build --locked` | Generate canonical IR, artifacts and input provenance. Use a new or empty output directory. |
| `arction diff BEFORE AFTER` | Report changes by element and property, plus potentially affected elements. |

`build` and `validate` accept `--candidate PACKAGE=COMMIT`, `--candidate-set PATH`, and `--report PATH`. Use `--worktree` to preview current source edits. Use `--vehicle-revision COMMIT` to replay an exact committed vehicle snapshot.

Toolchain releases use exact `v<major>.<minor>.<hotfix>` tags, such as `v0.1.0`. For release reproduction, check out the matching toolchain tag and use the version labels recorded in the vehicle lock. Set `ARCTION_TOOLCHAIN_VERSION` to the checked-out release tag to record it in the build provenance.

See the [vehicle quickstart](../ee-arch-vehicel-model1/README.md), [compiler and rules](docs/compiler.md), [artifact profiles](docs/artifact-profiles.md), and [GitHub Actions setup](docs/github-actions.md).
