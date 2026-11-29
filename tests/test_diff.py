"""Regression coverage for impact traversal over normalized IR snapshots."""

import pytest

from arction.diff import semantic_diff


def test_impact_follows_direct_and_transitive_links_across_snapshots():
    status = {"id": "adas.status", "spec": {"version": "1.0.0"}}
    consumer = {"id": "body.consumer"}
    deployment = {"id": "vehicle.deployment"}
    binding = {"id": "vehicle.binding"}
    before = {
        "irVersion": "1",
        "elements": [status, consumer, deployment, binding],
        "relationships": [
            {"source": "body.consumer", "target": "adas.status"},
            {"source": "adas.status", "target": "body.consumer"},
            {"source": "vehicle.deployment", "target": "body.consumer"},
        ],
    }
    after = {
        "irVersion": "1",
        "elements": [{**status, "spec": {"version": "1.1.0"}}, consumer, deployment, binding],
        "relationships": [{"source": "vehicle.binding", "target": "adas.status"}],
    }

    report = semantic_diff(before, after)

    assert report["impact"]["potentiallyAffectedIds"] == [
        "body.consumer", "vehicle.binding", "vehicle.deployment",
    ]


@pytest.mark.parametrize("relationships", [None, ["body.consumer"], [{"source": "body.consumer"}]])
def test_impact_rejects_malformed_relationships(relationships):
    baseline = {"irVersion": "1", "elements": [], "relationships": []}
    with pytest.raises(ValueError, match="Architecture IR relationship"):
        semantic_diff(baseline, {**baseline, "relationships": relationships})
