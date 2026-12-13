"""Decode original frames at presentation times. Derivatives are inspection-only."""

import hashlib
import io
import wave
from pathlib import Path
import av
from PIL import Image
from .provider import digest

VERSION = "pts-v1"


def windows(line):
    segments = line.evidence.history.segments
    return sorted((s.segment_start_ms, s.segment_end_ms) for s in segments)


def extract(path: Path, spans=(), *, at=None, crop=None, approved=()):
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if crop and crop not in approved:
        raise ValueError("unapproved crop")
    if path.suffix == ".jpg":
        if spans or at is not None:
            raise ValueError("timestamp on still")
        frames = [(None, Image.open(io.BytesIO(data)).convert("RGB"))]
    else:
        with av.open(io.BytesIO(data)) as video:
            duration = int(video.duration / 1000)
            ranges = sorted(spans or [(0, duration)])
            if any(a < 0 or a >= b or b > duration + 50 for a, b in ranges):
                raise ValueError("invalid video interval")
            targets = (
                [at]
                if at is not None
                else sorted(
                    {
                        t
                        for a, b in ranges
                        for t in [a + (b - a) // 2, *range(a, b, 1000)]
                    }
                )
            )
            if not all(any(a <= t < b for a, b in ranges) for t in targets):
                raise ValueError("timestamp outside delivered window")
            frames = []
            for f in video.decode(video=0):
                ms = int(f.pts * f.time_base * 1000)
                if ms < targets[0] or not any(a <= ms < b for a, b in ranges):
                    continue
                frames.append((ms, f.to_image()))
                targets = [t for t in targets if t > ms]
                if not targets:
                    break
            if not frames or (at is not None and abs(frames[0][0] - at) > 100):
                raise ValueError("frame unavailable")
    if crop:
        w, h = frames[0][1].size
        x, y, r, b = crop
        if not (0 <= x < r <= w and 0 <= y < b <= h):
            raise ValueError("invalid crop")
        frames = [(ms, im.crop(crop)) for ms, im in frames]
    key = digest([sha, VERSION, sorted(spans), at, crop, [ms for ms, _ in frames]])
    return key, frames


def sound(path, span):
    a, b = span
    if a < 0 or a >= b:
        raise ValueError("invalid audio range")
    samples = bytearray()
    with av.open(str(path)) as src:
        if not src.streams.audio:
            return None
        convert = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for packet in src.decode(audio=0):
            for f in convert.resample(packet):
                start = int(f.pts * f.time_base * 16000)
                lo = max(0, a * 16 - start)
                hi = min(f.samples, b * 16 - start)
                if hi > lo:
                    samples.extend(bytes(f.planes[0])[2 * lo : 2 * hi])
    if not samples:
        return None
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(samples)
    return buf.getvalue()


def png(image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def sheet(frames):
    from PIL import ImageDraw

    cols = min(4, len(frames))
    canvas = Image.new(
        "RGB", (cols * 224, 244 * ((len(frames) + cols - 1) // cols)), "white"
    )
    for i, (ms, img) in enumerate(frames):
        thumb = img.copy()
        thumb.thumbnail((224, 222))
        x = i % cols * 224
        y = i // cols * 244
        canvas.paste(thumb, (x, y))
        ImageDraw.Draw(canvas).text(
            (x, y + 222), str(ms) + " ms" if ms is not None else "still", fill="black"
        )
    return canvas


def observe(session, key, frames, cache):
    schema = {
        "type": "object",
        "properties": {
            k: {"type": "string"}
            for k in (
                "visible_text",
                "product_offer",
                "action_scene",
                "language",
                "uncertain",
            )
        },
        "required": [
            "visible_text",
            "product_offer",
            "action_scene",
            "language",
            "uncertain",
        ],
        "additionalProperties": False,
    }

    def valid(d):
        if (
            not isinstance(d, dict)
            or set(d) != set(schema["required"])
            or not all(isinstance(x, str) for x in d.values())
        ):
            raise ValueError("bad observation")
        return d

    return session.ask(
        "Inspect actual pixels. Transcribe visible headlines, addresses and CTA verbatim, give language, product identity, offers and actions. Frame labels are original times. Mark unreadable or absent details unknown. No causal or approval claims.",
        schema,
        valid,
        media=(png(sheet(frames) if len(frames) > 1 else frames[0][1]),),
        cache=cache,
        label="vision",
        context=["visual-v2", key],
    )


def listen(session, wav, cache):
    def valid(d):
        if (
            not isinstance(d, dict)
            or set(d) != {"speech"}
            or not isinstance(d["speech"], str)
        ):
            raise ValueError()
        return d["speech"]

    return session.ask(
        "listen-v1 Transcribe only audible speech. If none or unclear return unknown.",
        dict(
            type="object",
            properties={"speech": dict(type="string")},
            required=["speech"],
        ),
        valid,
        media=(wav,),
        cache=cache,
        label="audio",
    )
