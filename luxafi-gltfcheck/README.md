# AssetRisk — glTF handoff preflight (v0.1.0)

You exported a 3D model, sent a ZIP to a client, and the geometry or textures disappear on their computer. AssetRisk checks the **delivered package**, not the source workstation. It produces a per-model list of referenced local assets, counts their bytes, and reports package risks before a manual renderer/browser test.

No dependencies except Python 3.10+; no Blender, GPU, upload, extraction, or paid API needed.

## Why this matters

Real reports from Khronos's Blender importer/exporter tracker illustrate the problem:
* [Issue #1278](https://github.com/KhronosGroup/glTF-Blender-IO/issues/1278): a glTF import failed when its separate binary resource was not kept with it. AssetRisk checks references against the handed-off package.
* [Issue #405](https://github.com/KhronosGroup/glTF-Blender-IO/issues/405): separate texture filenames containing invalid URI characters affected interoperability with other tools. AssetRisk flags raw spaces, invalid escapes, and query/fragment paths.
* [Issue #759](https://github.com/KhronosGroup/glTF-Blender-IO/issues/759): users requested relative texture folder export. AssetRisk handles nested model/texture paths, including safe relative parent paths within an explicitly supplied package root.

These are motivation, not assertions that the historical bugs are unrepaired. The official [glTF 2.0 specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html) describes external URIs, buffers and GLB padding.

The excellent official [Khronos glTF Validator](https://github.com/KhronosGroup/glTF-Validator) already checks model conformance, external resources and many more data-level rules. Use it for format validation. AssetRisk is a deliberately narrow companion: audit the actual distribution ZIP without extraction, detect case/Unicode collisions and unsafe/nonportable names, manifest deduplicated dependencies per model, detect missing files after packaging, and run a minimal dependency gate using only Python. It does **not** replace the official validator. No comparison benchmark or uniqueness claim has been made.

## Run

From this folder (Windows: use `py -3` if needed):

```sh
python3 gltfcheck.py examples/valid --strict
python3 gltfcheck.py examples/broken
python3 gltfcheck.py path/to/model.gltf
python3 gltfcheck.py path/to/delivery.zip --json --strict
python3 -m unittest -v
```

The synthetic valid package contains a triangle and one binary resource. The intentionally broken package has a missing geometry file and a case-mismatched texture. They require no downloads.

A directory is the package root; use the full client handoff folder. A single model uses its parent as root, audits only that model but checks package filenames in that parent tree. Relative parent paths are allowed only when they remain inside the root. To share an entire nested package, select its root instead.

Exit code 0: no errors (and no warnings with `--strict`). Exit code 1: findings exceeded limits or one or more errors (or warnings with strict). Exit code 2: CLI misuse. JSON reports contain relative model/resource paths, finding codes, and total unique local dependency bytes per model. Manifest excludes embedded data; shared resources are counted once per model, not once per package.

## Checks

- glTF JSON, basic GLB v2 header/JSON/BIN lengths, duplicate JSON properties and nonfinite JSON values.
- Relative percent-encoded filenames resolved against the model; report missing resources, case/Unicode mismatches, absolute/remote references, escape outside package root, malformed URI and raw query/fragment.
- Duplicate ZIP files, unsafe paths, Windows reserved names, case/Unicode collisions including directory names, archive/directory symlinks and encrypted ZIP members.
- Positive declared buffer lengths, truncated referenced buffers, bufferView ranges, missing buffer URIs (extension cases warn), GLB BIN padding and basic base64 data-URI decoding; image URI vs bufferView and embedded image metadata.
- Recursively inspect all .gltf and .glb package members. No external network access or execution of asset code.

## Limitations

This is a preflight, not a security scanner, format conformance validator, image decoder, or renderer. Resource byte lengths use filesystem or ZIP metadata; referenced members' content, archive CRCs, and texture decoding are **not** validated. GLB later extension chunks and extension-specific dependencies are not interpreted. No animation, accessor, geometry, material, compressed texture, visual QA, or actual viewer validation. Network resources are deliberately rejected for self-contained handoffs, even where other viewers accept them. Raw spaces must be percent-encoded; encoded separators are treated as ambiguous. Non-base64 data URIs are outside scope. The checker assumes a stable local input (do not run on a directory being modified by an untrusted process).

Bounded auditing: 20,000 ZIP entries / portable directory files, 1,000 models, 16 MiB JSON per model and 128 MiB aggregate JSON, 3,000 returned findings. Very large packages need a dedicated validator. A clean run is not a production approval.

## Review status

Early open-source release. Licensed under MIT; see the repository LICENSE.
