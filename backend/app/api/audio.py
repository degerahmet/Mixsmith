"""What the audio engine supports on this machine."""

from typing import get_args

from fastapi import APIRouter
from pydantic import BaseModel

from app.audio import effects, io

router = APIRouter(prefix="/audio", tags=["audio"])


class AudioCapabilities(BaseModel):
    import_extensions: list[str]
    export_formats: list[str]
    effects: list[str]
    max_chain_length: int
    ffmpeg_available: bool


@router.get("/capabilities", response_model=AudioCapabilities, summary="Audio engine features")
def capabilities() -> AudioCapabilities:
    effect_types = [
        model.model_fields["type"].default for model in get_args(get_args(effects.Effect)[0])
    ]
    return AudioCapabilities(
        import_extensions=sorted(io.EXTENSIONS),
        export_formats=list(get_args(io.WriteFormat)),
        effects=effect_types,
        max_chain_length=effects.MAX_CHAIN_LENGTH,
        ffmpeg_available=io.ffmpeg_path() is not None,
    )
