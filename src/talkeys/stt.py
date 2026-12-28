"""Offline speech-to-text via onnx-asr: GigaAM-v4 for Russian (punctuation
and capitalization built in), Parakeet TDT v3 for English. Models are
downloaded from Hugging Face into `paths.MODELS_DIR` on first use (install.sh
does it up front) — plain files, not the shared Hugging Face cache, whose
blob symlinks onnxruntime rejects ("External data path escapes model
directory")."""
import os
import re
from collections.abc import Callable
from typing import Final

from . import paths

SAMPLE_RATE: Final = 16000
BYTES_PER_SECOND = SAMPLE_RATE * 2  # mono s16le
# (onnx-asr model name, quantization). int8 takes about a third of the memory
# of full precision, and is still more accurate than the GigaAM-v3 it replaced.
MODEL_BY_LANG = {
    "ru": ("gigaam-v4-e2e-rnnt", "int8"),
    "en": ("nemo-parakeet-tdt-0.6b-v3", "int8"),
}
VAD_MODEL = "silero"
# Speech starts above the first probability and ends below the second.
SPEECH_STARTS, SPEECH_ENDS = 0.5, 0.35
VAD_FRAME_SAMPLES = 512
VAD_FRAMES = 31  # about a second: what the detector needs to hear to be sure
# onnx-asr's own rule for gluing tokens into text: a token's leading space
# starts a new word, except at the very start and before punctuation.
_SPACE_PATTERN = re.compile(r"\A\s|\s\B|(\s)\b")


def load(lang: str) -> Callable[[bytes, bytes], str]:
    """Loads the model for `lang` and returns `transcribe(pcm, context)`:
    16 kHz mono s16le `pcm` to text. `context` is audio said right before
    `pcm` (already typed): it is recognized together with `pcm` so the model
    hears the whole sentence, but only the words of `pcm` are returned."""
    import numpy as np
    import onnx_asr
    import onnxruntime

    options = onnxruntime.SessionOptions()
    # Leave half the cores to the desktop: dictation must never make the
    # machine stutter.
    options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    model_name, quantization = MODEL_BY_LANG[lang]
    model = onnx_asr.load_model(
        model_name, paths.MODELS_DIR / model_name, quantization=quantization, sess_options=options
    ).with_timestamps()

    def recognize(audio: bytes):
        waveform = (np.frombuffer(audio, dtype=np.int16) / 32768).astype(np.float32)
        return model.recognize(waveform, sample_rate=SAMPLE_RATE)

    def transcribe(pcm: bytes, context: bytes = b"") -> str:
        if context:
            result = recognize(context + pcm)
            if result.tokens is not None and result.timestamps is not None:
                return text_after(result.tokens, result.timestamps, len(context) / BYTES_PER_SECOND)
        return recognize(pcm).text  # no context, or a model without timestamps

    return transcribe


def load_speech_detector() -> Callable[[bytes], bool]:
    """Returns `is_speech(chunk)` for successive chunks of one 16 kHz mono
    s16le stream. A neural detector, not a loudness threshold: a noisy room
    can be louder than the voice."""
    import numpy as np
    import onnx_asr
    import onnxruntime
    from onnx_asr.vad import AudioChunk, AudioStream

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    vad = onnx_asr.load_vad(VAD_MODEL, paths.MODELS_DIR / VAD_MODEL, sess_options=options).vad
    heard = np.zeros(VAD_FRAMES * VAD_FRAME_SAMPLES, dtype=np.float32)
    speaking = False

    def is_speech(chunk: bytes) -> bool:
        nonlocal heard, speaking
        samples = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype=np.int16)
        heard = np.concatenate((heard, (samples / 32768).astype(np.float32)))[-len(heard) :]
        stream = AudioStream([AudioChunk(heard[None], np.array([len(heard)]))], batch_size=1)
        new_frames = -(-len(samples) // VAD_FRAME_SAMPLES)
        frames = list(vad.iter_probabilities(stream, SAMPLE_RATE))[-new_frames:]
        probability = max((float(np.max(frame.probabilities)) for frame in frames), default=0.0)
        speaking = probability > (SPEECH_ENDS if speaking else SPEECH_STARTS)
        return speaking

    return is_speech


def text_after(tokens: list[str], timestamps: list[float], seconds: float) -> str:
    """The text of the words that start at or after `seconds`. A word cut by
    the boundary belongs to the context: it was already typed."""
    start = next(
        (
            index
            for index, (token, timestamp) in enumerate(zip(tokens, timestamps))
            if timestamp >= seconds and (index == 0 or token[:1].isspace())
        ),
        len(tokens),
    )
    return re.sub(_SPACE_PATTERN, lambda match: " " if match.group(1) else "", "".join(tokens[start:]))
