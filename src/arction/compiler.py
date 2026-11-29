"""Parse, link, and validate the locked ee-arch/v1 model sources."""

from __future__ import annotations

from dataclasses import dataclass, replace
from ipaddress import AddressValueError, IPv4Address
import json
import re
from typing import Any, Iterable, Iterator

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry
from referencing.exceptions import Unresolvable
import yaml
from yaml.nodes import MappingNode, Node, SequenceNode

from .model import (
    ArchitectureIR, CommunicationBinding, Component, Connection, Consumption, DataType,
    Deployment, ECU, Element, Event, Frame, Network, Relationship, Requirement,
    ServiceInterface, Signal, SourceLocation,
)
from .resolution import ConfigLoader, InputFile
from .rules import validate_semantics

_TAG = "tag:yaml.org,2002:"
_IDENTITY = re.compile(r"[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)+")
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


class ModelLoader(ConfigLoader):
    """Safe YAML loader with YAML 1.2 scalar resolution and unique string keys."""

    yaml_implicit_resolvers = {
        initial: [(tag, regex) for tag, regex in resolvers if tag not in {
            _TAG + "bool", _TAG + "int", _TAG + "float", _TAG + "timestamp",
        }]
        for initial, resolvers in ConfigLoader.yaml_implicit_resolvers.items()
    }

    def construct_scalar(self, node):
        value = super().construct_scalar(node)
        value.encode("utf-8")
        return value


def _construct_int(loader: ModelLoader, node: Node) -> int:
    value = loader.construct_scalar(node)
    digits = value.lstrip("+-")
    if digits.startswith("0x"):
        return int(value, 16)
    if digits.startswith("0o"):
        return int(value, 8)
    return int(value, 10)


ModelLoader.add_implicit_resolver(_TAG + "bool", re.compile(r"(?:true|True|TRUE|false|False|FALSE)\Z"), "tTfF")
ModelLoader.add_implicit_resolver(_TAG + "int", re.compile(r"(?:[+-]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)\Z"), "-+0123456789")
ModelLoader.add_implicit_resolver(
    _TAG + "float",
    re.compile(r"(?:[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[+-]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))\Z"),
    "-+.0123456789",
)
ModelLoader.add_constructor(_TAG + "int", _construct_int)


@dataclass(frozen=True)
class Diagnostic:
    rule_id: str
    element_id: str | None
    source: SourceLocation | None
    message: str

    def __str__(self) -> str:
        context = f" {self.element_id}" if self.element_id else ""
        location = f" ({self.source})" if self.source else ""
        return f"{self.rule_id}{context}{location}: {self.message}"

    def to_dict(self) -> dict:
        return {
            "ruleId": self.rule_id,
            "elementId": self.element_id,
            "source": self.source.to_dict() if self.source else None,
            "severity": "error",
            "message": self.message,
        }


class CompilationError(ValueError):
    def __init__(self, diagnostics: Iterable[Diagnostic]):
        self.diagnostics = tuple(diagnostics)
        super().__init__("\n".join(map(str, self.diagnostics)))


def _path_line(node: Node, path: Iterable[Any]) -> int:
    for part in path:
        if isinstance(node, MappingNode):
            next_node = next((value for key, value in node.value if key.value == part), None)
            if next_node is None:
                break
            node = next_node
        elif isinstance(node, SequenceNode):
            node = node.value[part]
        else:
            break
    return node.start_mark.line + 1


def _normalize_ip(value: str | None) -> str | None:
    if value is not None:
        _string(value, "ipAddress")
        try:
            return str(IPv4Address(value))
        except AddressValueError:
            return value  # The network rule reports invalid allocations with element context.
    return None


def _contract_version(value: Any) -> str:
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise ValueError("version must have three numeric components without leading zeroes")
    return value


def _integer(value: Any) -> int:
    if type(value) is int or (isinstance(value, float) and value.is_integer()):
        return int(value)
    raise ValueError(f"expected an integer, got {value!r}")


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _sequence(spec: dict, name: str) -> list:
    value = spec[name]
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a sequence")
    return value


def _spec_properties(spec: dict, *required: str, optional: tuple[str, ...] = ()) -> None:
    unknown = spec.keys() - set(required) - set(optional)
    if unknown:
        raise ValueError(f"unsupported ee-arch/v1 properties: {', '.join(sorted(unknown))}")


def _parse_element(document: dict) -> Element:
    _spec_properties(document, "apiVersion", "kind", "metadata", "spec")
    if document["apiVersion"] != "ee-arch/v1":
        raise ValueError("apiVersion must be ee-arch/v1")
    _spec_properties(document["metadata"], "id", "owner")
    element_id = document["metadata"]["id"]
    owner = document["metadata"]["owner"]
    if not isinstance(element_id, str) or not _IDENTITY.fullmatch(element_id) or not isinstance(owner, str):
        raise ValueError("metadata requires a string ID in namespace.element form and a string owner")
    spec = document["spec"]
    kind = document["kind"]
    if kind == DataType.kind:
        _spec_properties(spec, "base")
        if spec["base"] not in ("boolean", "uint8", "uint16"):
            raise ValueError(f"data type base {spec['base']!r} is unsupported by this compiler profile")
        return DataType(element_id, owner, spec["base"])
    if kind == Requirement.kind:
        _spec_properties(spec, "text")
        return Requirement(element_id, owner, _string(spec["text"], "text"))
    if kind == ECU.kind:
        _spec_properties(spec, "cpuCapacityPercent", "memoryCapacityMiB", "connections")
        items = _sequence(spec, "connections")
        for item in items:
            _spec_properties(item, "networkRef", optional=("ipAddress",))
        connections = tuple(sorted(
            (Connection(item["networkRef"], _normalize_ip(item.get("ipAddress"))) for item in items),
            key=lambda item: (item.network_ref, item.ip_address or ""),
        ))
        return ECU(element_id, owner, _integer(spec["cpuCapacityPercent"]), _integer(spec["memoryCapacityMiB"]), connections)
    if kind == Network.kind:
        _spec_properties(spec, "protocol", optional=("vlanId",))
        if spec["protocol"] not in ("ETHERNET", "CAN"):
            raise ValueError(f"network protocol {spec['protocol']!r} is unsupported by this compiler profile")
        vlan = _integer(spec["vlanId"]) if "vlanId" in spec else None
        return Network(element_id, owner, spec["protocol"], vlan)
    if kind == Component.kind:
        _spec_properties(spec, "provides", "requires")
        items = _sequence(spec, "requires")
        for item in items:
            _spec_properties(item, "serviceRef", "version")
        requirements = tuple(sorted(
            (Consumption(item["serviceRef"], _contract_version(item["version"])) for item in items),
            key=lambda item: (item.service_ref, item.version),
        ))
        return Component(element_id, owner, tuple(sorted(_sequence(spec, "provides"))), requirements)
    if kind == ServiceInterface.kind:
        _spec_properties(spec, "version", "events", "satisfies")
        items = _sequence(spec, "events")
        for item in items:
            _spec_properties(item, "name", "typeRef")
        events = tuple(sorted(
            (Event(_string(item["name"], "event name"), item["typeRef"]) for item in items),
            key=lambda item: (item.name, item.type_ref),
        ))
        return ServiceInterface(element_id, owner, _contract_version(spec["version"]), events,
                                tuple(sorted(_sequence(spec, "satisfies"))))
    if kind == Deployment.kind:
        _spec_properties(spec, "componentRef", "ecuRef", "cpuBudgetPercent", "memoryBudgetMiB")
        return Deployment(element_id, owner, spec["componentRef"], spec["ecuRef"],
                          _integer(spec["cpuBudgetPercent"]), _integer(spec["memoryBudgetMiB"]))
    if kind == CommunicationBinding.kind:
        _spec_properties(spec, "serviceRef", "networkRef", "serviceId")
        return CommunicationBinding(element_id, owner, spec["serviceRef"], spec["networkRef"], _integer(spec["serviceId"]))
    if kind == Frame.kind:
        _spec_properties(spec, "networkRef", "canId", "dlc", "transmitterRef", "receiverRefs")
        return Frame(element_id, owner, spec["networkRef"], _integer(spec["canId"]), _integer(spec["dlc"]),
                     spec["transmitterRef"], tuple(sorted(_sequence(spec, "receiverRefs"))))
    if kind == Signal.kind:
        _spec_properties(spec, "frameRef", "typeRef", "startBit", "bitLength")
        return Signal(element_id, owner, spec["frameRef"], spec["typeRef"], _integer(spec["startBit"]), _integer(spec["bitLength"]))
    raise ValueError(f"kind {kind!r} is unsupported by this compiler profile")


def _read_source(source: InputFile, validator: Draft202012Validator, diagnostics: list[Diagnostic]) -> Iterator[tuple[Element, SourceLocation]]:
    loader = None
    location = SourceLocation(source.package, source.namespace, source.path, source.revision, 1)
    try:
        loader = ModelLoader(source.content.decode("utf-8"))
        count = 0
        while loader.check_data():
            count += 1
            location = replace(location, document=count)
            node = loader.get_node()
            location = replace(location, line=node.start_mark.line + 1)
            document = loader.construct_document(node)
            metadata = document.get("metadata") if isinstance(document, dict) else None
            element_id = metadata.get("id") if isinstance(metadata, dict) else None
            element_id = element_id if isinstance(element_id, str) else None
            errors = list(validator.iter_errors(document))
            for error in errors:
                path = "/".join(map(str, error.absolute_path))
                where = replace(location, line=_path_line(node, error.absolute_path))
                diagnostics.append(Diagnostic("SCHEMA-001", element_id, where, f"/{path}: {error.message}"))
            if not errors:
                try:
                    yield _parse_element(document), location
                except (KeyError, AttributeError, TypeError, ValueError, OverflowError) as exc:
                    diagnostics.append(Diagnostic("SCHEMA-001", element_id, location, f"unsupported model structure: {exc}"))
        if not count:
            diagnostics.append(Diagnostic("YAML-001", None, location, "model file contains no documents"))
    except (Unresolvable, SchemaError) as exc:
        diagnostics.append(Diagnostic("SCHEMA-001", None, location, f"invalid model schema reference: {exc}"))
    except (UnicodeError, yaml.YAMLError, RecursionError, ValueError) as exc:
        if mark := getattr(exc, "problem_mark", None):
            location = replace(location, line=mark.line + 1)
        diagnostics.append(Diagnostic("YAML-001", None, location, str(exc)))
    finally:
        if loader is not None:
            loader.dispose()


def _reference_specs(element: Element) -> Iterator[tuple[str, str, type[Element]]]:
    if isinstance(element, ECU):
        for index, connection in enumerate(element.connections):
            yield f"connections[{index}].networkRef", connection.network_ref, Network
    elif isinstance(element, Component):
        for index, service_id in enumerate(element.provides):
            yield f"provides[{index}]", service_id, ServiceInterface
        for index, consumption in enumerate(element.requires):
            yield f"requires[{index}].serviceRef", consumption.service_ref, ServiceInterface
    elif isinstance(element, ServiceInterface):
        for index, event in enumerate(element.events):
            yield f"events[{index}].typeRef", event.type_ref, DataType
        for index, requirement_id in enumerate(element.satisfies):
            yield f"satisfies[{index}]", requirement_id, Requirement
    elif isinstance(element, Deployment):
        yield "componentRef", element.component_ref, Component
        yield "ecuRef", element.ecu_ref, ECU
    elif isinstance(element, CommunicationBinding):
        yield "serviceRef", element.service_ref, ServiceInterface
        yield "networkRef", element.network_ref, Network
    elif isinstance(element, Frame):
        yield "networkRef", element.network_ref, Network
        yield "transmitterRef", element.transmitter_ref, ECU
        for index, receiver_id in enumerate(element.receiver_refs):
            yield f"receiverRefs[{index}]", receiver_id, ECU
    elif isinstance(element, Signal):
        yield "frameRef", element.frame_ref, Frame
        yield "typeRef", element.type_ref, DataType


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON Schema key {key!r}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"invalid JSON Schema number {value!r}")


def compile_model(
    sources: Iterable[InputFile], schema: bytes | dict, *, vehicle: str, variant: str,
) -> ArchitectureIR:
    """Return a normalized, fully validated IR or raise CompilationError."""
    try:
        if isinstance(schema, bytes):
            schema = json.loads(schema.decode("utf-8"), object_pairs_hook=_unique_json_object,
                                parse_constant=_reject_json_constant)
        if not isinstance(schema, dict) or schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
            raise ValueError("expected a JSON Schema Draft 2020-12 object")
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, registry=Registry())
    except (ValueError, RecursionError, SchemaError) as exc:
        raise CompilationError([Diagnostic("SCHEMA-001", None, None, f"invalid model schema: {exc}")]) from exc

    diagnostics: list[Diagnostic] = []
    entries: dict[str, Element] = {}
    locations: dict[str, SourceLocation] = {}
    for source in sorted(sources, key=lambda item: (item.package, item.path, item.revision)):
        for element, location in _read_source(source, validator, diagnostics):
            if (element.owner, element.id.split(".")[0]) != (source.namespace, source.namespace):
                diagnostics.append(Diagnostic("OWN-001", element.id, location,
                    f"metadata.owner and the ID prefix must equal package namespace {source.namespace!r}"))
            if element.id in entries:
                diagnostics.append(Diagnostic("OWN-001", element.id, location,
                    f"duplicate ID, already declared at {locations[element.id]}"))
            else:
                entries[element.id] = element
                locations[element.id] = location
    if not entries and not diagnostics:
        diagnostics.append(Diagnostic("SCHEMA-001", None, None, "the model has no resources"))
    if diagnostics:
        raise CompilationError(diagnostics)

    relationships = []
    for element in entries.values():
        for property_path, target_id, expected in _reference_specs(element):
            if not isinstance(target_id, str) or not _IDENTITY.fullmatch(target_id):
                diagnostics.append(Diagnostic("SCHEMA-001", element.id, locations[element.id],
                    f"{property_path} must be a string ID in namespace.element form"))
                continue
            target = entries.get(target_id)
            if not isinstance(target, expected):
                detail = f"found {target.kind}" if target else "target is missing"
                diagnostics.append(Diagnostic("REF-001", element.id, locations[element.id],
                    f"{property_path} must refer to a {expected.kind}, {target_id!r}: {detail}"))
            else:
                relationships.append(Relationship(element.id, property_path, target_id))
    if diagnostics:
        raise CompilationError(diagnostics)

    elements = tuple(entries[element_id] for element_id in sorted(entries))
    for rule_id, element_id, message in validate_semantics(elements):
        diagnostics.append(Diagnostic(rule_id, element_id, locations[element_id], message))
    if diagnostics:
        raise CompilationError(diagnostics)

    return ArchitectureIR(vehicle, variant, elements, tuple(sorted(relationships)), locations)
