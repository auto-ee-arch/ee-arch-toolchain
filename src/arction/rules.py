"""Blocking static checks over ee-arch/v1 elements with typed references."""

from __future__ import annotations

from collections import defaultdict
from ipaddress import AddressValueError, IPv4Address
from typing import Iterator, TypeVar

from .model import (
    CommunicationBinding, Component, DataType, Deployment, ECU, Element, Frame,
    Network, ServiceInterface, Signal,
)

Issue = tuple[str, str, str]
T = TypeVar("T", bound=Element)


def _index(elements: tuple[Element, ...], element_type: type[T]) -> dict[str, T]:
    return {element.id: element for element in elements if isinstance(element, element_type)}


def _network_rules(
    networks: dict[str, Network], ecus: dict[str, ECU], frames: dict[str, Frame],
    connections: dict[str, set[str]],
) -> Iterator[Issue]:
    ips: dict[tuple[str, IPv4Address], str] = {}
    for ecu in ecus.values():
        seen_networks = set()
        for item in ecu.connections:
            network = networks[item.network_ref]
            if network.id in seen_networks:
                yield "NET-001", ecu.id, f"connections declares network {network.id} more than once"
            seen_networks.add(network.id)
            if network.protocol != "ETHERNET":
                if item.ip_address is not None:
                    yield "NET-001", ecu.id, f"remove the IP allocation on non-Ethernet network {network.id}"
                continue
            try:
                address = IPv4Address(item.ip_address or "")
            except AddressValueError:
                yield "NET-001", ecu.id, f"supply a valid IPv4 address on Ethernet network {network.id}"
                continue
            assigned_to = ips.setdefault((network.id, address), ecu.id)
            if assigned_to != ecu.id:
                yield "NET-001", ecu.id, f"IPv4 address {address} on {network.id} is already assigned to {assigned_to}"

    for network in networks.values():
        if network.vlan_id is not None and (network.protocol != "ETHERNET" or not 1 <= network.vlan_id <= 4094):
            yield "NET-002", network.id, "vlanId is allowed on Ethernet only and must be in 1..4094"

    frame_ids: dict[tuple[str, int], str] = {}
    for frame in frames.values():
        if networks[frame.network_ref].protocol != "CAN" or not 0 <= frame.can_id <= 2047:
            yield "NET-003", frame.id, "declare a CAN network and an 11-bit canId in 0..2047"
        existing = frame_ids.setdefault((frame.network_ref, frame.can_id), frame.id)
        if existing != frame.id:
            yield "NET-003", frame.id, f"canId {frame.can_id} on {frame.network_ref} already belongs to {existing}"
        if frame.transmitter_ref in frame.receiver_refs:
            yield "NET-003", frame.id, "the transmitter must differ from all receivers"
        for ecu in (frame.transmitter_ref, *frame.receiver_refs):
            if frame.network_ref not in connections[ecu]:
                yield "NET-003", frame.id, f"connect ECU {ecu} to CAN network {frame.network_ref}"


def _binding_rules(
    networks: dict[str, Network], bindings: dict[str, CommunicationBinding],
) -> Iterator[Issue]:
    binding_ids: dict[tuple[str, int], str] = {}
    service_bindings: dict[tuple[str, str], str] = {}
    for binding in bindings.values():
        network = networks[binding.network_ref]
        if network.protocol != "ETHERNET" or not 1 <= binding.service_id <= 65534:
            yield "COM-001", binding.id, "declare an Ethernet network and a SOME/IP serviceId in 1..65534"
        existing = binding_ids.setdefault((network.id, binding.service_id), binding.id)
        if existing != binding.id:
            yield "COM-001", binding.id, f"serviceId {binding.service_id} on {network.id} already belongs to {existing}"
        previous = service_bindings.setdefault((network.id, binding.service_ref), binding.id)
        if previous != binding.id:
            yield "COM-001", binding.id, f"{binding.service_ref} already has binding {previous} on {network.id}"


def _version_components(version: str) -> tuple[tuple[int, str], ...]:
    return tuple((len(part), part) for part in version.split("."))


def _service_rules(
    components: dict[str, Component], services: dict[str, ServiceInterface],
    bindings: dict[str, CommunicationBinding], networks: dict[str, Network],
    deployments_by_component: dict[str, list[Deployment]], connections: dict[str, set[str]],
) -> Iterator[Issue]:
    providers: dict[str, list[str]] = defaultdict(list)
    for component in components.values():
        for service_id in component.provides:
            providers[service_id].append(component.id)
    binding_networks: dict[str, set[str]] = defaultdict(set)
    for binding in bindings.values():
        if networks[binding.network_ref].protocol == "ETHERNET":
            binding_networks[binding.service_ref].add(binding.network_ref)

    for service in services.values():
        count = len(providers[service.id])
        if count != 1:
            yield "COM-002", service.id, f"declare exactly one provider component, found {count} ({', '.join(providers[service.id]) or 'none'})"
        if len({event.name for event in service.events}) != len(service.events):
            yield "COM-002", service.id, "event names must be unique within the service interface"
        if not service.satisfies:
            yield "REQ-001", service.id, "link at least one Requirement through satisfies"

    for component in components.values():
        seen_requirements: set[str] = set()
        for required in component.requires:
            service = services[required.service_ref]
            if service.id in seen_requirements:
                yield "COM-002", component.id, f"declare only one minimum version for required service {service.id}"
            seen_requirements.add(service.id)
            given = _version_components(service.version)
            minimum = _version_components(required.version)
            if given[0] != minimum[0] or given < minimum:
                yield "COM-002", component.id, f"{service.id} version {service.version} is incompatible with minimum {required.version} on the same major version"
            if len(providers[service.id]) != 1:
                continue  # COM-002 reports the missing or ambiguous provider.
            provider = providers[service.id][0]
            provider_deployments = deployments_by_component[provider]
            consumer_deployments = deployments_by_component[component.id]
            if len(provider_deployments) != 1 or len(consumer_deployments) != 1:
                continue  # DEP-001 reports the missing or ambiguous deployment.
            source = provider_deployments[0].ecu_ref
            target = consumer_deployments[0].ecu_ref
            if source != target and not binding_networks[service.id] & connections[source] & connections[target]:
                yield "COM-004", component.id, f"bind {service.id} to an Ethernet network connecting {source} and {target}"


def _signal_rules(
    signals: dict[str, Signal], frames: dict[str, Frame], types: dict[str, DataType],
) -> Iterator[Issue]:
    layouts: dict[str, list[Signal]] = defaultdict(list)
    for signal in signals.values():
        frame = frames[signal.frame_ref]
        data_type = types[signal.type_ref]
        if signal.bit_length != data_type.bit_width:
            yield "COM-003", signal.id, f"bitLength must be {data_type.bit_width} for {data_type.id}"
        if signal.start_bit + signal.bit_length > frame.dlc * 8:
            yield "COM-003", signal.id, f"bits [{signal.start_bit}, {signal.start_bit + signal.bit_length}) exceed {frame.id}'s {frame.dlc}-byte payload"
        layouts[frame.id].append(signal)

    for frame_id, layout in layouts.items():
        rightmost_end = 0
        rightmost_signal = ""
        for signal in sorted(layout, key=lambda item: (item.start_bit, item.id)):
            if signal.start_bit < rightmost_end:
                yield "COM-003", signal.id, f"bit range overlaps {rightmost_signal} on {frame_id}"
            end = signal.start_bit + signal.bit_length
            if end > rightmost_end:
                rightmost_end = end
                rightmost_signal = signal.id


def _deployment_rules(
    components: dict[str, Component], ecus: dict[str, ECU], deployments: dict[str, Deployment],
    by_component: dict[str, list[Deployment]],
) -> Iterator[Issue]:
    for component in components.values():
        count = len(by_component[component.id])
        if count != 1:
            yield "DEP-001", component.id, f"declare exactly one deployment to an ECU, found {count}"

    by_ecu: dict[str, list[Deployment]] = defaultdict(list)
    for deployment in deployments.values():
        by_ecu[deployment.ecu_ref].append(deployment)
    for ecu in ecus.values():
        allocations = by_ecu[ecu.id]
        cpu = sum(item.cpu_budget_percent for item in allocations)
        memory = sum(item.memory_budget_mib for item in allocations)
        if cpu > ecu.cpu_capacity_percent:
            yield "RES-001", ecu.id, f"allocated CPU {cpu}% exceeds declared capacity {ecu.cpu_capacity_percent}%"
        if memory > ecu.memory_capacity_mib:
            yield "RES-002", ecu.id, f"allocated memory {memory} MiB exceeds declared capacity {ecu.memory_capacity_mib} MiB"


def validate_semantics(elements: tuple[Element, ...]) -> Iterator[Issue]:
    ecus = _index(elements, ECU)
    networks = _index(elements, Network)
    components = _index(elements, Component)
    services = _index(elements, ServiceInterface)
    bindings = _index(elements, CommunicationBinding)
    deployments = _index(elements, Deployment)
    frames = _index(elements, Frame)
    connections = {ecu.id: {connection.network_ref for connection in ecu.connections} for ecu in ecus.values()}
    by_component: dict[str, list[Deployment]] = defaultdict(list)
    for deployment in deployments.values():
        by_component[deployment.component_ref].append(deployment)

    yield from _network_rules(networks, ecus, frames, connections)
    yield from _binding_rules(networks, bindings)
    yield from _service_rules(components, services, bindings, networks, by_component, connections)
    yield from _signal_rules(_index(elements, Signal), frames, _index(elements, DataType))
    yield from _deployment_rules(components, ecus, deployments, by_component)
