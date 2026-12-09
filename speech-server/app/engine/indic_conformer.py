from typing import Optional
import numpy as np
from app.engine.base import BaseSTTEngine, TranscriptionResponse


class IndicConformerEngine(BaseSTTEngine):
    """
    Stub for AI4Bharat IndicConformer backend.
    Explicitly raises NotImplementedError to prevent dummy responses.
    Production deployments must use MODEL_BACKEND=faster-whisper.
    """

    def __init__(
        self,
        model_name_or_path: str = "ai4bharat/indicconformer_stt_hybrid",
        device: str = "auto",
        compute_type: str = "auto",
        max_concurrent: int = 10,
    ):
        self.model_name_or_path = model_name_or_path
        self._requested_device = device
        self.device = "cpu"
        self._loaded = False

    def load(self) -> None:
        raise NotImplementedError(
            "IndicConformer backend is not implemented in this release. "
            "AI4Bharat IndicConformer requires NVIDIA NeMo toolkit and custom PyTorch CTC decoders. "
            "Please configure MODEL_BACKEND=faster-whisper (the primary production engine) "
            "or MODEL_BACKEND=fake (for automated tests)."
        )

    def is_loaded(self) -> bool:
        return False

    def get_info(self) -> dict:
        return {
            "model": self.model_name_or_path,
            "device": self.device,
            "status": "not_implemented",
        }

    async def transcribe(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        language: Optional[str] = None,
        with_timestamps: bool = True,
    ) -> TranscriptionResponse:
        raise NotImplementedError(
            "IndicConformer backend is not implemented. Please use MODEL_BACKEND=faster-whisper."
        )
