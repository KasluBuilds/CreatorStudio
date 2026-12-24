"""transcription_engines: implementations behind `media_analysis.TranscriptionProvider`, an importer and a measuring tool.

  FfmpegWhisperProvider   local speech recognition through the `whisper` filter of the installed ffmpeg
  ExternalProvider        any engine of another project, run as its own program (ENGINE_PROTOCOL.md)
  import_transcript       SRT, WebVTT and whisper JSON written by another tool -> a media_analysis Transcript
  export_transcript       Transcript -> SRT / WebVTT for a person to check
  evaluate                compare a transcript with a known-correct reference (TRANSCRIPTION_ENGINE_BRIEF.md section 6)

No engine is chosen for the project (decision Q11 is open) and every transcript stays unverified until a person reviews it.
"""
from .chunking import Chunk, plan_chunks
from .errors import EngineError
from .external import EngineFile, ExternalProvider, choose, discover, load_engine_file
from .evaluate import DEFAULT_FILLERS, Evaluation, evaluate, format_table
from .ffmpeg_whisper import FfmpegWhisperProvider, read_model_info, transcribe_wav
from .process import RunResult, default_runner
from .subtitles import export_transcript, import_transcript, to_srt, to_vtt

__all__ = ["Chunk", "DEFAULT_FILLERS", "EngineError", "EngineFile", "Evaluation", "ExternalProvider", "FfmpegWhisperProvider",
           "RunResult", "choose", "default_runner", "discover", "evaluate", "export_transcript", "format_table", "import_transcript",
           "load_engine_file", "plan_chunks",
           "read_model_info", "to_srt", "to_vtt", "transcribe_wav"]
