# ARENA Blender Header Formats V1

## Supported header families

ARENA distinguishes three cases before any Blender project is opened:

1. **Legacy raw header (Blender 2.x–4.x):** 12 bytes. The header begins with `BLENDER`, followed by pointer-width marker, endian marker, and a three-digit Blender version code.
2. **Blender 5 raw header:** 17 bytes. The header begins with `BLENDER`, followed by a two-digit file-format version, pointer-width marker, flags, endian marker, and a four-digit Blender version code.
3. **Compressed .blend file:** Zstandard magic `28 b5 2f fd` or legacy gzip magic `1f 8b`. The static header validator records the compression type and returns `deferred`; it does not attempt decompression or infer Blender compatibility from compressed bytes.

Blender 5 enables compressed .blend saving by default in factory settings. The compressed file is opened only by the pinned Blender runtime inside the disposable inspection container, with automatic script execution disabled. The resulting report includes the actual Blender version and is checked against the manifest's declared compatibility range before it can become eligible.

## Safety and evidence boundaries

- A recognized signature is not proof that the entire project is valid or safe.
- A raw header pass establishes only header structure, pointer width, byte order, embedded version, and declared compatibility.
- A compressed signature is a routing decision, not a pass. Its status remains deferred until isolated inspection.
- The container inspector accepts raw, Zstandard, and gzip signatures, but opens only the fixed staged input path.
- No header check resolves storage locators, reads linked assets, runs project scripts, or changes manifest lifecycle.

## Upstream format references

- [Blender 5.0 core release notes](https://developer.blender.org/docs/release_notes/5.0/core/)
- [Blender 5.0 save/load manual](https://docs.blender.org/manual/en/5.0/editors/preferences/save_load.html)
- [Blender project issue: compressed blend files by default](https://projects.blender.org/blender/blender/issues/135735)
