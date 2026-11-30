# Generated artifact profiles

`arction build --locked` generates artifacts from the validated Architecture IR. `build.provenance.json` records the vehicle and package version selections, tool versions, output paths and the toolchain release tag when `ARCTION_TOOLCHAIN_VERSION` is set. `artifact.profiles.json` identifies the profiles and the source CAN bus for each DBC. Integration tests compare the generated files byte for byte across repeat builds.

| Output | Mapping |
| --- | --- |
| `<network>.dbc` | One file per classic CAN network. Map attached ECUs to nodes, frames to standard 11-bit messages, and signals to unsigned little-endian fields with unit scale and zero offset. Frame size, sender, receivers, start bit and width come from the IR. |
| `vehicle.arxml` | AUTOSAR R24-11 signal sample. Each modeled signal contributes a fixed-length `SYSTEM-SIGNAL` and an `I-SIGNAL` with the modeled bit length and a resolved reference to the system signal. The sample omits PDU/frame mappings, deployment, service bindings and data type configuration. |
| `topology.svg` | Static physical view of ECU and network nodes. Each edge comes from an ECU connection in the IR. SVG nodes and edges carry the model IDs. |

DBC names map dots to two underscores and hyphens to one underscore. This profile uses a 32-character limit for node, frame and signal symbols. ARXML uses the same encoding with a kind-specific prefix and a 128-character short-name limit. If a required symbol collides or exceeds its profile limit, the build fails and preserves the diagnostic. The format profiles describe a static synthetic exchange.

## Reproduce format checks

The Docker suite parses DBC with `cantools` in strict mode and checks the resulting frame and signal properties. It uses `lxml` to independently check the ARXML signal lengths and references, along with the SVG topology nodes and edges. [cantools database documentation](https://cantools.readthedocs.io/en/stable/#cantools.database.load_file)

For the official ARXML schema check, use `AUTOSAR_00053.xsd` and its companion `xml.xsd` from AUTOSAR's published R24-11 archive. Extract them to the same directory. The schema files are supplied separately from the example. [AUTOSAR R24-11 schema archive](https://www.autosar.org/fileadmin/standards/R24-11/FO/AUTOSAR_FO_MMOD_XMLSchema.zip)

```sh
docker compose -f ee-arch-toolchain/compose.yaml run --rm \
  -v /absolute/path/to/extracted/schema:/autosar-schema:ro \
  -e ARCTION_AUTOSAR_XSD=/autosar-schema/AUTOSAR_00053.xsd \
  --entrypoint python arction -m pytest /opt/arction/tests/test_artifacts.py -p no:cacheprovider
```
