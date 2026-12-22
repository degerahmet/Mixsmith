"""Mixsmith's audio engine: decoding, analysis, effects, and offline mixing.

Everything here is pure computation on files and NumPy arrays. It knows nothing about
the database or HTTP, so the API, scripts, and the MCP server can all call it.

Conventions:

- Audio buffers are ``float32`` arrays shaped ``(channels, frames)``.
- Levels are in dBFS (0 dBFS is a full-scale sample), loudness in LUFS.
- Every function is deterministic: the same input gives the same output, bit for bit.
"""

from app.audio.types import AudioBuffer

__all__ = ["AudioBuffer"]
