# subject_detection

Finds visible faces in a recording and follows them under anonymous numbers, so that an upright cut can keep people in the picture. Status:
**implemented; tested with a made-up detector on generated clips, and tried once with the real model on clips made from one public-domain portrait. Not used on real
footage; `production` calls it for the shorts when `people_model` is set.**

```
python -B -m subject_detection "<video>" --model <file> [--from S] [--to S] [--json]
```

**Nobody is identified.** Faces are compared by place and size, never by how they look. A number is a place that was followed, not a person: whoever leaves
and returns gets a new number after 1.5 s, and somebody else who appears at the same place sooner, or right after a cut, keeps the old one. No picture and
no feature of a face is stored; the result holds only places over time. Everything runs on this computer.

**The model** is optional and not in the repository: `face_detection_yunet_2023mar.onnx` (YuNet, 230 KB, MIT licence) from the address in `detector.py`. Only the file with the
recorded checksum is accepted. It needs the Python packages `onnxruntime` and `numpy`. Without any of them the answer is "unavailable" and the estimate from movement
(`short_form/motion.py`) stays in use.

```python
detector = FaceDetector(model_file)                # raises Unavailable
rows = subject_hints(path, a, b, width=w, height=h, detector=detector)      # for derive_shorts(subject_hints={source_id: rows}); [] = no answer; an error of the detector itself is raised
```

- Four pictures a second. A face is followed while it moves less than about one of its own widths between two pictures, and for 1.5 s while it is turned away.
- Several people in front give one row that holds them all. If they are further apart than an upright picture shows, `short_form` shows the whole picture with bars.
  A face half as high as the largest one counts as background.
- The width kept is 2.4 times the face, about the shoulders. All these numbers are PROPOSED.
- Rows are marked `estimated`, so the short keeps its remark that nobody checked the framing.

Limits: when two people cross and one is hidden for a moment, their numbers can change places. A cut inside a second joins both places for that second. People seen from behind, from the side or very small are not found; faces on posters and screens are; who is speaking is not known; hands and objects are not found (movement
is better for those). About 0.1 to 0.2 s per picture on the development machine while other work was running.
