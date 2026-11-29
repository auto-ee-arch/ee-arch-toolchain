"""Compatibility and resolution boundaries for candidate model schemas."""

import pytest

from arction.compiler import CompilationError, compile_model
from arction.resolution import InputFile

SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema"}
VALID_MODEL = b"""apiVersion: ee-arch/v1
kind: DataType
metadata: {id: shared.status, owner: shared}
spec: {base: uint8}
"""


@pytest.mark.parametrize(("model", "message"), [
    (VALID_MODEL.replace(b"shared.status", b"12"), "string ID"),
    (VALID_MODEL.replace(b"uint8", b"uint32"), "unsupported by this compiler profile"),
    (VALID_MODEL.replace(b"base: uint8", b"base: uint8, unit: synthetic"), "unsupported ee-arch/v1 properties"),
    (b"""apiVersion: ee-arch/v1
kind: ServiceInterface
metadata: {id: shared.status, owner: shared}
spec: {version: 12, events: [{name: Status, typeRef: shared.uint8}], satisfies: []}
""", "version must have three numeric components"),
])
def test_permissive_candidate_schema_cannot_expand_the_ir_profile(model, message):
    assert len(compile_model([InputFile("schema", "shared", "models/status.yaml", "baseline", VALID_MODEL)],
                             SCHEMA, vehicle="demo", variant="baseline").elements) == 1
    source = InputFile("schema", "shared", "models/status.yaml", "candidate", model)
    with pytest.raises(CompilationError) as error:
        compile_model([source], SCHEMA, vehicle="demo", variant="baseline")
    diagnostic, = error.value.diagnostics
    assert diagnostic.rule_id == "SCHEMA-001"
    assert diagnostic.source.path == source.path
    assert diagnostic.source.revision == "candidate"
    assert message in diagnostic.message


@pytest.mark.parametrize("external_schema", ["https://example.invalid/schema.json", "file:///example/model.schema.json"])
def test_candidate_schema_external_references_fail_closed(external_schema):
    candidate_schema = {**SCHEMA, "$ref": external_schema}
    source = InputFile("schema", "shared", "models/status.yaml", "candidate", VALID_MODEL)
    with pytest.raises(CompilationError) as error:
        compile_model([source], candidate_schema, vehicle="demo", variant="baseline")
    diagnostic, = error.value.diagnostics
    assert diagnostic.rule_id == "SCHEMA-001"
    assert diagnostic.source.path == source.path
    assert "invalid model schema reference" in diagnostic.message
