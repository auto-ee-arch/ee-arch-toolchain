"""Independently parse artifacts and verify their mappings against the fixture."""

import os

import cantools
from lxml import etree
import pytest

from arction.cli import main


@pytest.fixture()
def generated(project, tmp_path):
    _workspace, args = project
    output = tmp_path / "artifacts"
    assert main(["build", *args, "--out", str(output)]) == 0
    return output


def test_dbc_round_trips_through_cantools(generated):
    database = cantools.database.load_file(generated / "platform__body_can.dbc", strict=True)
    assert {node.name for node in database.nodes} == {"platform__central_hpc", "platform__front_zone"}
    assert len(database.messages) == 1
    message = database.messages[0]
    assert (message.name, message.length, message.is_extended_frame) == ("vehicle__example_status_frame", 2, False)
    assert message.frame_id == 1280
    assert message.senders == ["platform__front_zone"]
    assert {signal.name: (signal.start, signal.length) for signal in message.signals} == {
        "vehicle__example_door_status": (0, 1), "vehicle__example_status_counter": (8, 8),
    }
    for signal in message.signals:
        assert signal.receivers == ["platform__central_hpc"]
        assert signal.byte_order == "little_endian"
        assert not signal.is_signed
        assert signal.scale == 1


def test_arxml_maps_lengths_and_resolves_system_signal_references(generated):
    ns = {"a": "http://autosar.org/schema/r4.0"}
    root = etree.parse(generated / "vehicle.arxml", etree.XMLParser(no_network=True, resolve_entities=False))
    package = root.find("a:AR-PACKAGES/a:AR-PACKAGE", ns)
    name = package.findtext("a:SHORT-NAME", namespaces=ns)
    elements = package.find("a:ELEMENTS", ns)
    system_signals = {f"/{name}/{system.findtext('a:SHORT-NAME', namespaces=ns)}"
                      for system in elements.findall("a:SYSTEM-SIGNAL", ns)}
    actual = {}
    for signal in elements.findall("a:I-SIGNAL", ns):
        reference = signal.find("a:SYSTEM-SIGNAL-REF", ns)
        assert reference.get("DEST") == "SYSTEM-SIGNAL"
        assert reference.text in system_signals
        actual[reference.text] = signal.findtext("a:LENGTH", namespaces=ns)
    assert actual == {
        "/ArctionSignals/System_vehicle__example_door_status": "1",
        "/ArctionSignals/System_vehicle__example_status_counter": "8",
    }


def test_arxml_validates_against_published_autosar_xsd(generated):
    schema_path = os.environ.get("ARCTION_AUTOSAR_XSD")
    if schema_path is None:
        pytest.skip("Set ARCTION_AUTOSAR_XSD to the published AUTOSAR_00053.xsd")
    parser = etree.XMLParser(no_network=True, resolve_entities=False)
    schema = etree.XMLSchema(etree.parse(schema_path, parser))
    schema.assertValid(etree.parse(generated / "vehicle.arxml", parser))


def test_topology_preserves_all_physical_connections(generated):
    ns = {"s": "http://www.w3.org/2000/svg"}
    topology = etree.parse(generated / "topology.svg")
    ecus = {"platform.central-hpc", "platform.front-zone"}
    networks = {"platform.body-can", "platform.vehicle-ethernet"}
    assert {node.get("data-element-id") for node in topology.findall("s:g", ns)} == ecus | networks
    assert {(edge.get("data-source"), edge.get("data-target")) for edge in topology.findall("s:line", ns)} == {
        (ecu, network) for ecu in ecus for network in networks
    }


def test_unrepresentable_required_dbc_symbol_blocks_build(project, tmp_path, capsys):
    workspace, args = project
    model_path = workspace.vehicle_dir / "models/model.yaml"
    model = model_path.read_text(encoding="utf-8")
    model_path.write_text(model.replace("vehicle.example-door-status,", "vehicle." + "a" * 40 + ","), encoding="utf-8")
    assert main(["validate", *args, "--worktree"]) == 0
    output = tmp_path / "unsupported"
    assert main(["build", *args, "--worktree", "--out", str(output)]) == 1
    assert "32-character symbol limit" in capsys.readouterr().err
    assert not output.exists()
