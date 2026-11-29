# GitHub pull-request validation

The vehicle, schema, platform, Body and ADAS repositories each include an `Architecture validation` workflow with an `Architecture gate` job. The wrapper checks out the toolchain release and vehicle baseline from their respective `refs/tags/<version>` refs. Toolchain releases, vehicle baselines and published GitHub Action references use exact `v<major>.<minor>.<hotfix>` tags. The job uses read-only repository access and discards checkout credentials. The tagged toolchain builds the Docker image. Candidate commits supply model data to containers with a read-only workspace and no network access.

## Revisions selected by CI

| Trigger | Comparison baseline | Candidate build |
| --- | --- | --- |
| Vehicle pull request | Vehicle tag selected by `ARCTION_VEHICLE_VERSION` and its lockfile | The event's vehicle test-merge commit and its lockfile, with optional exact overrides declared in `ci/candidates.json` in that revision |
| Schema, platform, Body or ADAS pull request | Vehicle tag selected by `ARCTION_VEHICLE_VERSION` and its lockfile | The same vehicle revision and lockfile with the incoming package replaced by its test-merge commit and optional peer overrides from the candidate package's committed `ci/candidates.json` |
| Vehicle manual dispatch | Vehicle tag selected by `ARCTION_VEHICLE_VERSION` and its lockfile | The same vehicle revision and lockfile with overrides from the `candidates` input |

The vehicle checkout provides the baseline tag's commit ID to the compiler. GitHub exposes the candidate test-merge commit ID as `github.sha` for `pull_request` workflows. Each workflow fetches model history for reachable revisions. Unavailable revisions fail the gate. [GitHub pull-request events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)

A candidate set maps the manifest's package keys to their full 40-character Git commit IDs. The manifest maps each package key to a repository. Packages outside the candidate set keep their locked revisions. Use a vehicle PR or a vehicle workflow dispatch to evaluate coordinated revisions. Manual dispatch uses the workflow available from the vehicle repository's default branch and requires published candidate commits reachable from fetched refs.

```json
{
  "adas": "<full Git commit ID of the ADAS candidate>",
  "body": "<full Git commit ID of the Body candidate>"
}
```

The synthetic ADAS-only candidate fails when its version 2 provider meets the locked version 1 Body consumer. The coordinated candidate passes when it also selects the Body v2 consumer. To validate a coordinated model PR, pin prepared peer model commits in that PR's `ci/candidates.json`. Add the mapping in a separate commit so both owners can refer to existing immutable revisions. The workflow supplies the PR's own package revision, and the compiler rejects a duplicate package key. To activate revised packages in a vehicle baseline, commit a lockfile containing their final, reviewed revisions. When changing the vehicle source, commit the source first, then generate and commit the refreshed lockfile.

## Hosted setup and evidence

The templates use the six sibling repository names under one GitHub owner. The cross-repository checkout steps require public read access. Private deployments require organization-managed credentials with cross-repository read access and a workflow review covering fork restrictions. Hosted checks require publication and configuration.

1. Publish the six repositories and retain the branches or tags containing locked and candidate revisions. The example manifest uses `arction-model-v1.0.0` in the four model repositories. Publish the toolchain release tag on the reviewed commit for that version and the vehicle release tag on the approved vehicle commit containing its lockfile. The build requires the toolchain, Python and library version labels to match that lockfile.
2. Set the repository or organization Actions variables `ARCTION_TOOLCHAIN_VERSION` and `ARCTION_VEHICLE_VERSION` to the exact release tags for their respective repositories. Both default to `v0.1.0`. The gate records the selected toolchain tag as `toolchainRelease` and the resolved vehicle revision as `vehicleRevision` in build provenance. [GitHub Actions variables](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables)
3. Run representative valid and invalid PRs. The valid PR should pass the `Architecture gate` job. For an invalid PR, set one deployed ECU's `memoryCapacityMiB` below its allocation and check for `RES-002`. Run the ADAS-only and coordinated candidate sets from the vehicle workflow to check both outcomes.
4. Require the GitHub Actions `Architecture gate` check for merges to `main`. Enable strict up-to-date checking and require review from designated owners for workflow changes. Protect the toolchain and vehicle release tags and the Actions variables through the same review process. [GitHub ruleset status checks](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-status-checks-to-pass-before-merging) [GitHub code owners](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)
5. Keep the hosted run links and `architecture-evidence` artifacts with the PR or vehicle release record. The artifact contains build logs, validation JSON, both successful builds and their semantic diff. A failed build reports the diagnostics reached before it stopped.

The toolchain repository runs its test suite inside Docker on toolchain pull requests. It checks out the vehicle tag selected by `ARCTION_VEHICLE_VERSION`, uses the model commits in that lockfile as fixtures, and uploads pytest logs, JUnit results and coverage in the `toolchain-test-evidence` artifact.

## Reproduce the gate locally

The hosted composite action uses the same script. Run it from a workspace containing the six Git repositories. Check out the released toolchain version before setting `ARCTION_TOOLCHAIN_VERSION` to its tag. Choose a fresh workspace-relative evidence path for each run.

```bash
workspace="$HOME/eearch"
toolchain="$workspace/ee-arch-toolchain"
vehicle_version=v0.1.0
vehicle_commit="$(git -C "$workspace/ee-arch-vehicel-model1" rev-parse --verify "refs/tags/${vehicle_version}^{commit}")"
adas_commit="$(git -C "$workspace/ee-arch-domain-adas" rev-parse arction-candidate-v2)"
body_commit="$(git -C "$workspace/ee-arch-domain-body" rev-parse arction-candidate-v2)"

ARCTION_TOOLCHAIN_VERSION=v0.1.0 bash "$toolchain/ci/architecture-gate.sh" \
  "$workspace" "$toolchain" "$vehicle_commit" "$vehicle_commit" \
  ci-evidence/corrected '' \
  "adas=$adas_commit" "body=$body_commit"
```

The sixth argument can name a workspace-relative candidate-set file. Pass it as an empty string to supply only individual `PACKAGE=COMMIT` arguments.
