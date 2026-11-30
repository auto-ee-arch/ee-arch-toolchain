# GitHub pull-request validation

The vehicle, schema, platform, Body and ADAS repositories each include an `Architecture validation` workflow with an `Architecture gate` job. Toolchain and model packages, vehicle baselines and published GitHub Actions use exact `v<major>.<minor>.<hotfix>` tags. The job uses read-only repository access and discards checkout credentials. The tagged toolchain builds the Docker image. Candidate sources enter containers through a read-only workspace with no network access.

## Revisions selected by CI

| Trigger | Comparison baseline | Candidate build |
| --- | --- | --- |
| Vehicle pull request | Vehicle tag selected by `ARCTION_VEHICLE_VERSION` | The vehicle PR checkout and its lockfile, with optional package tag overrides from that checkout's `ci/candidates.json` |
| Schema, platform, Body or ADAS pull request | Vehicle tag selected by `ARCTION_VEHICLE_VERSION` | The same tagged vehicle release with the incoming package replaced by its PR checkout and optional peer package tag overrides from the PR's `ci/candidates.json` |
| Vehicle manual dispatch | Vehicle tag selected by `ARCTION_VEHICLE_VERSION` | The same tagged vehicle release with package tag overrides from the `candidates` input |

GitHub supplies the PR test-merge snapshot to the workflow checkout. The gate reads the checked-out PR source internally and uses the named release tags for the vehicle baseline and model package versions. A missing release tag fails the gate. [GitHub pull-request events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)

A candidate set maps package keys from the manifest to exact release tags. Packages outside the candidate set keep their locked versions. Use a vehicle PR or manual vehicle workflow dispatch to evaluate coordinated versions. Manual dispatch uses the workflow on the vehicle repository's default branch and requires the candidate tags to be published in their model repositories.

```json
{
  "adas": "v2.0.0",
  "body": "v2.0.0"
}
```

The ADAS-only candidate fails when its version 2 provider meets the locked version 1 Body consumer. The coordinated candidate passes when it also selects the Body v2 consumer. To validate a coordinated model PR, list published peer package tags in that PR's `ci/candidates.json`. The workflow supplies the PR's own package snapshot. Each package key can be selected once. To activate reviewed package versions, set `version` for each affected package in the vehicle manifest, commit the manifest and source updates, generate and commit the refreshed lockfile, and tag the approved vehicle commit.

## Hosted setup and evidence

The templates use the six sibling repository names under one GitHub owner. The cross-repository checkout steps require public read access. Private deployments require organization-managed credentials with cross-repository read access and a workflow review covering fork restrictions. Hosted checks require publication and configuration.

1. Publish and retain the package tags in their owning repositories. The `v0.2.0` vehicle release locks the four model packages at `v1.0.0`. Publish the `v0.2.0` toolchain tag on its reviewed commit and the `v0.2.0` vehicle tag on the approved commit containing the v2 manifest, models and lock. Leave the historical `v0.1.0` tags in place. Historical replay also requires the original Git history referenced by the v1 lockfile.
2. Set the repository or organization Actions variables `ARCTION_TOOLCHAIN_VERSION` and `ARCTION_VEHICLE_VERSION` to the exact release tags for their repositories. Both default to `v0.2.0`. The toolchain, Python and library version labels must match the vehicle lock. Build provenance includes the selected release tags. [GitHub Actions variables](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables)
3. Run representative valid and invalid PRs. The valid PR should pass the `Architecture gate` job. For an invalid PR, set one deployed ECU's `memoryCapacityMiB` below its allocation and check for `RES-002`. Run the ADAS-only and coordinated candidate sets from the vehicle workflow to check both outcomes.
4. Require the GitHub Actions `Architecture gate` check for merges to `main`. Enable strict up-to-date checking and require review from designated owners for workflow changes. Protect all published release tags from modification or deletion and apply the same review process to Actions variables. [GitHub ruleset status checks](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-status-checks-to-pass-before-merging) [GitHub code owners](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)
5. Keep the hosted run links and `architecture-evidence` artifacts with the PR or vehicle release record. The artifact contains build logs, validation JSON, both successful builds and their semantic diff. A failed build reports the diagnostics reached before it stopped.

The toolchain repository runs its test suite inside Docker on toolchain pull requests. It checks out the selected vehicle tag and uses the corresponding locked model versions as fixtures. The `toolchain-test-evidence` artifact contains pytest logs, JUnit results and coverage.

## Reproduce the gate locally

The hosted composite action uses the same script. Run it from a workspace containing the six Git repositories. Check out the released toolchain version before setting `ARCTION_TOOLCHAIN_VERSION` to its tag. Choose a fresh workspace-relative evidence path for each run.

```bash
workspace="$HOME/eearch"
toolchain="$workspace/ee-arch-toolchain"
ARCTION_TOOLCHAIN_VERSION=v0.2.0 bash "$toolchain/ci/architecture-gate.sh" \
  "$workspace" "$toolchain" v0.2.0 same \
  ci-evidence/corrected '' \
  adas=v2.0.0 body=v2.0.0
```

`same` builds from the selected vehicle release for both sides of the comparison and applies package overrides to the candidate. The sixth argument can name a workspace-relative candidate-set file. Pass an empty string to supply individual `PACKAGE=VERSION` arguments.
