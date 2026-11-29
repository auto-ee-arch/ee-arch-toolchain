"""Typed intermediate representation for the ee-arch/v1 profile."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from types import MappingProxyType
from typing import Any, ClassVar, Literal, Mapping, TypeVar


@dataclass(frozen=True)
class SourceLocation:
    package: str
    namespace: str
    path: str
    revision: str
    document: int
    line: int = 1

    def to_dict(self) -> dict:
        return _plain(self)

    def __str__(self) -> str:
        return f"{self.package}:{self.path}:{self.line} (document {self.document}, {self.revision})"


def _camel(name: str) -> str:
    first, *rest = name.split("_")
    return first + "".join("MiB" if part == "mib" else part.capitalize() for part in rest)


def _plain(value: Any) -> Any:
    if is_dataclass(value):
        return {
            _camel(data_field.name): _plain(attribute)
            for data_field in fields(value)
            if (attribute := getattr(value, data_field.name)) is not None
        }
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


@dataclass(frozen=True)
class Element:
    id: str
    owner: str
    kind: ClassVar[str]

    def to_dict(self) -> dict:
        spec = _plain(self)
        del spec["id"], spec["owner"]
        return {"id": self.id, "kind": self.kind, "owner": self.owner, "spec": spec}


@dataclass(frozen=True)
class DataType(Element):
    kind = "DataType"
    base: Literal["boolean", "uint8", "uint16"]

    @property
    def bit_width(self) -> int:
        return {"boolean": 1, "uint8": 8, "uint16": 16}[self.base]


@dataclass(frozen=True)
class Requirement(Element):
    kind = "Requirement"
    text: str


@dataclass(frozen=True)
class Connection:
    network_ref: str
    ip_address: str | None = None


@dataclass(frozen=True)
class ECU(Element):
    kind = "ECU"
    cpu_capacity_percent: int
    memory_capacity_mib: int
    connections: tuple[Connection, ...]


@dataclass(frozen=True)
class Network(Element):
    kind = "Network"
    protocol: Literal["ETHERNET", "CAN"]
    vlan_id: int | None = None


@dataclass(frozen=True)
class Consumption:
    service_ref: str
    version: str


@dataclass(frozen=True)
class Component(Element):
    kind = "Component"
    provides: tuple[str, ...]
    requires: tuple[Consumption, ...]


@dataclass(frozen=True)
class Event:
    name: str
    type_ref: str


@dataclass(frozen=True)
class ServiceInterface(Element):
    kind = "ServiceInterface"
    version: str
    events: tuple[Event, ...]
    satisfies: tuple[str, ...]


@dataclass(frozen=True)
class Deployment(Element):
    kind = "Deployment"
    component_ref: str
    ecu_ref: str
    cpu_budget_percent: int
    memory_budget_mib: int


@dataclass(frozen=True)
class CommunicationBinding(Element):
    kind = "CommunicationBinding"
    service_ref: str
    network_ref: str
    service_id: int


@dataclass(frozen=True)
class Frame(Element):
    kind = "Frame"
    network_ref: str
    can_id: int
    dlc: int
    transmitter_ref: str
    receiver_refs: tuple[str, ...]


@dataclass(frozen=True)
class Signal(Element):
    kind = "Signal"
    frame_ref: str
    type_ref: str
    start_bit: int
    bit_length: int


@dataclass(frozen=True, order=True)
class Relationship:
    source: str
    property: str
    target: str

    def to_dict(self) -> dict:
        return _plain(self)


T = TypeVar("T", bound=Element)


@dataclass(frozen=True)
class ArchitectureIR:
    vehicle: str
    variant: str
    elements: tuple[Element, ...]
    relationships: tuple[Relationship, ...]
    provenance: Mapping[str, SourceLocation]
    _index: Mapping[str, Element] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_index", MappingProxyType({element.id: element for element in self.elements}))
        object.__setattr__(self, "provenance", MappingProxyType(dict(self.provenance)))

    def by_id(self, element_id: str) -> Element:
        return self._index[element_id]

    def elements_of(self, element_type: type[T]) -> tuple[T, ...]:
        return tuple(element for element in self.elements if isinstance(element, element_type))

    def to_dict(self) -> dict:
        return {
            "irVersion": "1",
            "vehicle": self.vehicle,
            "variant": self.variant,
            "elements": [element.to_dict() for element in self.elements],
            "relationships": [relationship.to_dict() for relationship in self.relationships],
            "provenance": {element_id: loc.to_dict() for element_id, loc in self.provenance.items()},
        }
