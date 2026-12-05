"""Shared resource ceilings for untrusted Blender library inputs."""

# A hard input cap complements container memory/CPU limits and prevents
# unbounded host-side hashing or oversized files reaching the inspector.
MAX_BLEND_INPUT_BYTES = 2 * 1024 * 1024 * 1024
