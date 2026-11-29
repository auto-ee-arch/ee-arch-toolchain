"""Deterministic, bounded engineering artifacts for the validated MVP IR."""

from collections import defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET

from .model import ArchitectureIR, ECU, Frame, Network, Signal
from .resolution import canonical_json

AUTOSAR = "http://autosar.org/schema/r4.0"
AUTOSAR_SCHEMA = "AUTOSAR_00053.xsd"
SVG = "http://www.w3.org/2000/svg"


class ArtifactError(ValueError):
    """A required mapping cannot be represented by an output profile."""


def _symbols(ids: list[str], limit: int, context: str, prefix: str = "") -> dict[str, str]:
    encoded = {}
    owners = {}
    for element_id in ids:
        name = prefix + element_id.replace("-", "_").replace(".", "__")
        if len(name) > limit:
            raise ArtifactError(f"{context}: {element_id} exceeds the {limit}-character symbol limit")
        if name in owners:
            raise ArtifactError(f"{context}: {element_id} and {owners[name]} map to the same symbol {name}")
        encoded[element_id] = name
        owners[name] = element_id
    return encoded


def _xml(root: ET.Element) -> str:
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _text(parent: ET.Element, tag: str, value: str, attributes: dict | None = None) -> None:
    ET.SubElement(parent, tag, attributes or {}).text = value


def render_dbc(ir: ArchitectureIR, network: Network) -> str:
    if network.protocol != "CAN":
        raise ArtifactError(f"DBC: {network.id} must be a CAN network")
    attached = [ecu.id for ecu in ir.elements_of(ECU) if any(c.network_ref == network.id for c in ecu.connections)]
    nodes = _symbols(attached, 32, f"DBC nodes on {network.id}")
    frames = [frame for frame in ir.elements_of(Frame) if frame.network_ref == network.id]
    messages = _symbols([frame.id for frame in frames], 32, f"DBC frames on {network.id}")
    signals_by_frame = defaultdict(list)
    for signal in ir.elements_of(Signal):
        signals_by_frame[signal.frame_ref].append(signal)
    lines = [
        'VERSION "Arction synthetic classic CAN 1"', "", "NS_ :", "", "BS_:", "",
        f"BU_: {' '.join(sorted(nodes.values()))}",
    ]
    for frame in sorted(frames, key=lambda item: (item.can_id, item.id)):
        receivers = ",".join(nodes[receiver] for receiver in frame.receiver_refs)
        lines.extend(("", f"BO_ {frame.can_id} {messages[frame.id]}: {frame.dlc} {nodes[frame.transmitter_ref]}"))
        signals = sorted(signals_by_frame[frame.id], key=lambda item: (item.start_bit, item.id))
        names = _symbols([signal.id for signal in signals], 32, f"DBC signals on {frame.id}")
        for signal in signals:
            maximum = (1 << signal.bit_length) - 1
            layout = f"{signal.start_bit}|{signal.bit_length}@1+ (1,0) [0|{maximum}]"
            lines.append(f' SG_ {names[signal.id]} : {layout} "" {receivers}')
    return "\n".join(lines) + "\n"


def render_arxml(ir: ArchitectureIR) -> str:
    signals = ir.elements_of(Signal)
    ids = [signal.id for signal in signals]
    systems = _symbols(ids, 128, "ARXML system signals", "System_")
    interactions = _symbols(ids, 128, "ARXML interaction signals", "Interaction_")
    root = ET.Element("AUTOSAR", {
        "xmlns": AUTOSAR,
        "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
        "xsi:schemaLocation": f"{AUTOSAR} {AUTOSAR_SCHEMA}",
    })
    package = ET.SubElement(ET.SubElement(root, "AR-PACKAGES"), "AR-PACKAGE")
    package_name = "ArctionSignals"
    _text(package, "SHORT-NAME", package_name)
    elements = ET.SubElement(package, "ELEMENTS")
    for signal in signals:
        system = ET.SubElement(elements, "SYSTEM-SIGNAL")
        _text(system, "SHORT-NAME", systems[signal.id])
        _text(system, "DYNAMIC-LENGTH", "false")
        interaction = ET.SubElement(elements, "I-SIGNAL")
        _text(interaction, "SHORT-NAME", interactions[signal.id])
        _text(interaction, "LENGTH", str(signal.bit_length))
        _text(interaction, "SYSTEM-SIGNAL-REF", f"/{package_name}/{systems[signal.id]}", {"DEST": "SYSTEM-SIGNAL"})
    return _xml(root)


def render_topology(ir: ArchitectureIR) -> str:
    ecus, networks = ir.elements_of(ECU), ir.elements_of(Network)
    node_width = max(250, max((len(item.id) for item in (*ecus, *networks)), default=0) * 10 + 32)
    gap, padding, row_pitch, node_height = 140, 24, 72, 50
    right_x = padding + node_width + gap
    width, height = right_x + node_width + padding, max(len(ecus), len(networks)) * row_pitch + 106
    root = ET.Element("svg", {
        "xmlns": SVG, "viewBox": f"0 0 {width} {height}", "role": "img", "aria-labelledby": "title",
        "font-family": "system-ui, sans-serif",
    })
    _text(root, "title", f"{ir.vehicle} / {ir.variant} physical topology", {"id": "title"})
    ET.SubElement(root, "rect", {"width": str(width), "height": str(height), "fill": "#f2f6fa"})
    _text(root, "text", f"{ir.vehicle} / {ir.variant}", {
        "x": str(padding), "y": "32", "font-size": "20", "font-weight": "bold", "fill": "#17324a",
    })
    left = {ecu.id: 92 + index * row_pitch for index, ecu in enumerate(ecus)}
    right = {network.id: 92 + index * row_pitch for index, network in enumerate(networks)}
    for ecu in ecus:
        for connection in ecu.connections:
            ET.SubElement(root, "line", {
                "x1": str(padding + node_width), "y1": str(left[ecu.id] + node_height // 2),
                "x2": str(right_x), "y2": str(right[connection.network_ref] + node_height // 2),
                "stroke": "#55738d", "stroke-width": "2", "data-source": ecu.id,
                "data-target": connection.network_ref,
            })
    for title, group, coordinates, x, fill in (
        ("ECUs", ecus, left, padding, "#17324a"), ("Networks", networks, right, right_x, "#295b57"),
    ):
        _text(root, "text", title, {"x": str(x), "y": "70", "font-size": "15", "fill": fill})
        for item in group:
            y = coordinates[item.id]
            node = ET.SubElement(root, "g", {"data-element-id": item.id, "data-kind": item.kind})
            ET.SubElement(node, "rect", {
                "x": str(x), "y": str(y), "width": str(node_width), "height": str(node_height),
                "rx": "6", "fill": fill,
            })
            _text(node, "text", item.id, {"x": str(x + 12), "y": str(y + 21), "font-size": "14", "fill": "white"})
            label = item.protocol if isinstance(item, Network) else "ECU"
            _text(node, "text", label, {"x": str(x + 12), "y": str(y + 39), "font-size": "11", "fill": "#d0e4eb"})
    return _xml(root)


def generate_artifacts(ir: ArchitectureIR, output_dir: Path) -> dict[str, Path]:
    networks = [network for network in ir.elements_of(Network) if network.protocol == "CAN"]
    bus_names = _symbols([network.id for network in networks], 120, "DBC file names")
    dbc_files = {f"{bus_names[network.id]}.dbc": network for network in networks}
    profiles = {
        "dbc": {
            "profile": "classic-can-unsigned-le/v1",
            "files": {name: network.id for name, network in dbc_files.items()},
            "coverage": ["bus participants", "standard 11-bit frame IDs", "DLC", "signal layout and endpoints"],
        },
        "arxml": {
            "profile": "autosar-r24-11-signal-pairs/v1", "file": "vehicle.arxml", "schema": AUTOSAR_SCHEMA,
            "coverage": ["SYSTEM-SIGNAL and I-SIGNAL pairs", "fixed bit lengths", "in-package system-signal references"],
            "omissions": ["PDU and frame mappings", "system deployment", "service definitions", "data type configuration"],
        },
        "topology": {"profile": "physical-topology/v1", "file": "topology.svg", "coverage": ["ECUs", "networks", "connections"]},
    }
    contents = {name: render_dbc(ir, network) for name, network in dbc_files.items()}
    contents.update({
        "vehicle.arxml": render_arxml(ir), "topology.svg": render_topology(ir),
        "artifact.profiles.json": canonical_json(profiles),
    })
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for name, content in sorted(contents.items()):
        outputs[name] = output_dir / name
        outputs[name].write_text(content, encoding="utf-8")
    return outputs
