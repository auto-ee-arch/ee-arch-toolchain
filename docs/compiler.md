# Compiler and semantic rules

The compiler reads a UTF-8, multi-document `ee-arch/v1` model stream from each declared source path. YAML mappings require unique string keys. The parser rejects aliases and merge keys. The stream uses YAML 1.2 scalar resolution and the schema repository's JSON Schema Draft 2020-12 document. Schema references resolve from the supplied schema and its bundled resources.

The linker enforces package ownership, indexes stable IDs and resolves every reference against its declared target kind. Semantic checks run only after successful structural validation and linking. Blocking diagnostics identify the rule, element, source package, path, document, line and revision where available. Structural diagnostics identify the rejected property path when the schema provides one.

## Blocking semantic rules

| Rule | Scope and pass condition |
| --- | --- |
| `OWN-001` | IDs are unique across packages. Each ID prefix and `metadata.owner` equal the source package namespace. |
| `REF-001` | Every declared reference resolves to an element of the type required by its property. |
| `NET-001` | An ECU may connect once per network. Each Ethernet connection declares a valid IPv4 address, unique within that network. Connections on CAN omit IP allocations. |
| `NET-002` | Optional VLAN IDs are valid only on Ethernet and range from 1 to 4094. Each Ethernet Network is a separate address scope. |
| `NET-003` | Frames use a CAN Network and a standard 11-bit ID unique on that bus. Transmitter and receivers are distinct, and each connects to that bus. |
| `COM-001` | SOME/IP bindings use an Ethernet Network and a service ID in 1–65534. Each network has unique service IDs and at most one binding for a given service. |
| `COM-002` | Every ServiceInterface has exactly one provider component and unique event names. Each consumer declares one minimum version per service. The interface version must be at least that minimum and share its major version. |
| `COM-003` | Each signal fits its frame's declared payload, matches its data type's bit width and shares no bit positions with other signals in that frame. |
| `COM-004` | A service used across ECUs has an Ethernet binding on a network connected to both the provider and consumer ECUs. This rule assumes direct connectivity within one modeled network. |
| `DEP-001` | Each component is deployed to exactly one ECU in the compiled variant. |
| `RES-001` | Sum of allocated CPU budget percentages per ECU fits its declared capacity. |
| `RES-002` | Sum of allocated memory budgets in MiB per ECU fits its declared capacity. |
| `REQ-001` | Each service traces to at least one Requirement. |

The MVP models classic CAN and Ethernet connectivity, static deployments, one configuration and versioned event contracts. The rule set covers those modeled properties. Promotions to another profile may require separate rules for advanced routing, redundancy, timing, diagnostics or trust boundaries.

## Intermediate representation

`arction.compiler.compile_model()` returns an `ArchitectureIR`. Python callers iterate immutable typed `elements`, look up an element by ID with `by_id()`, use `elements_of()` for typed filtering and follow the `relationships` edges between IDs. Each edge records the source ID, the normalized property path and its resolved target ID. The provenance map associates each element ID with its source location.

`ArchitectureIR.to_dict()` emits IR version `1`. The model and relationship arrays are canonicalized by element identity, and unordered DSL lists are normalized before relationships are recorded. Source locations live under `provenance`, so formatting and document moves do not count as semantic changes. Byte-for-byte repeatability applies to locked inputs, including their source locations.

## Semantic diff and impact

`arction diff BEFORE AFTER` reports added, removed, and modified elements by stable ID. Modified elements include property paths and before and after values. The impact report follows direct and transitive references to changed elements in both snapshots. It lists potentially affected element IDs whose own properties were unchanged. Contract incompatibility is evaluated by the compiler's semantic rules.
