"""People in the picture: where a face is visible, followed under anonymous numbers. Nobody is identified; no picture and no feature of a
face is stored. Needs an optional model file; without it the answer is "unavailable". See README.md."""
from .detector import MODEL, Detection, FaceDetector, Unavailable
from .hints import hints_from
from .look import Look, look, subject_hints
from .tracks import Track, follow

__all__ = ["Detection", "FaceDetector", "Look", "MODEL", "Track", "Unavailable", "follow", "hints_from", "look", "subject_hints"]
