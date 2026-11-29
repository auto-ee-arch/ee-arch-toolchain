#!/usr/bin/env bash
set -euo pipefail

if (( $# < 5 )); then
    printf 'Usage: %s WORKSPACE TOOLCHAIN BASE_SHA CANDIDATE_SHA EVIDENCE_DIR [CANDIDATE_FILE] [KEY=SHA ...]\n' "$0" >&2
    exit 2
fi

workspace="$(cd -- "$1" && pwd -P)"
toolchain="$(cd -- "$2" && pwd -P)"
baseline_commit="$3"
candidate_commit="$4"
evidence_path="$5"
candidate_file="${6:-}"
shift 5
if (( $# > 0 )); then
    shift
fi

commit_pattern='^[0-9a-f]{40}$'
relative_pattern='^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$'
if [[ ! "$baseline_commit" =~ $commit_pattern || ! "$candidate_commit" =~ $commit_pattern ]]; then
    printf 'Baseline and candidate vehicle revisions must be full Git commit SHAs.\n' >&2
    exit 2
fi
if [[ ! "$evidence_path" =~ $relative_pattern ]] ||
    [[ -n "$candidate_file" && ! "$candidate_file" =~ $relative_pattern ]]; then
    printf 'Evidence and candidate paths must be workspace-relative.\n' >&2
    exit 2
fi

evidence_dir="$workspace/$evidence_path"
mkdir -p -- "$(dirname -- "$evidence_dir")"
mkdir -- "$evidence_dir"

candidate_args=()
if [[ -n "$candidate_file" ]]; then
    candidate_args+=(--candidate-set "/workspace/$candidate_file")
fi
for candidate in "$@"; do
    candidate_args+=(--candidate "$candidate")
done

image="arction-ci:run-$$"
docker build --provenance=false -t "$image" "$toolchain" 2>&1 \
    | tee "$evidence_dir/docker-build.log"
trap 'docker image rm "$image" >/dev/null 2>&1 || true' EXIT
runner=(
    docker run --rm --network none
    -v "$workspace:/workspace:ro"
    -v "$evidence_dir:/evidence"
    --user "$(id -u):$(id -g)"
    -e HOME=/tmp
    -e ARCTION_TOOLCHAIN_REVISION
    "$image"
)
locked_args=(
    build --locked --workspace /workspace
    --manifest /workspace/ee-arch-vehicel-model1/vehicle.manifest.yaml
)

"${runner[@]}" "${locked_args[@]}" \
    --vehicle-revision "$baseline_commit" --out /evidence/baseline \
    --report /evidence/baseline-validation.json 2>&1 \
    | tee "$evidence_dir/baseline.log"
"${runner[@]}" "${locked_args[@]}" \
    --vehicle-revision "$candidate_commit" --out /evidence/candidate \
    --report /evidence/candidate-validation.json "${candidate_args[@]}" 2>&1 \
    | tee "$evidence_dir/candidate.log"
"${runner[@]}" diff /evidence/baseline/architecture.ir.json /evidence/candidate/architecture.ir.json \
    --out /evidence/semantic-diff.json 2>&1 | tee "$evidence_dir/diff.log"
