"""A royalty-free soft pad made only with ffmpeg sources, ducked under the voice.

No downloaded audio: the bed is a few detuned sine tones forming a chord, with slow
tremolo, a low-pass and fades. The voice drives a sidechain compressor on the bed,
and the final mix is loudness-normalised to about -14 LUFS.
"""
from __future__ import annotations

# A soft A-minor-add9 voicing (Hz), each with a slightly detuned twin for width.
CHORD = [110.0, 164.81, 220.0, 261.63, 329.63, 493.88]
TARGET_LUFS = -14.0


def pad_filter(duration: float, out_label: str = "pad", volume: float = 0.10) -> str:
    """Filtergraph fragment producing a stereo pad of `duration` seconds at [out_label]."""
    d = f"{duration:.3f}"
    parts = []
    labels = []
    i = 0
    for f in CHORD:
        for detune in (0.0, 0.6):
            parts.append(f"sine=f={f + detune:.2f}:d={d}:sample_rate=48000[s{i}]")
            labels.append(f"[s{i}]")
            i += 1
    fade_out_start = max(0.0, duration - 2.0)
    parts.append(
        "".join(labels)
        + f"amix=inputs={len(labels)}:normalize=1,"
        + "tremolo=f=0.15:d=0.5,"
        + "lowpass=f=900,"
        + "aecho=0.8:0.6:120|240:0.25|0.15,"
        + f"volume={volume},"
        + "afade=t=in:st=0:d=2,"
        + f"afade=t=out:st={fade_out_start:.3f}:d=2,"
        + "aformat=sample_fmts=fltp:channel_layouts=stereo"
        + f"[{out_label}]"
    )
    return ";".join(parts)


def mix_filter(voice_in: str, duration: float, out_label: str = "aout") -> str:
    """Full filtergraph: voice at [voice_in] (e.g. '1:a') + pad, ducked, normalised.

    The output at [out_label] lasts exactly `duration` seconds.
    """
    d = f"{duration:.3f}"
    return ";".join([
        pad_filter(duration, "pad"),
        f"[{voice_in}]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"apad,atrim=0:{d},asplit=2[vmain][vsc]",
        "[pad][vsc]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350:makeup=1[ducked]",
        f"[vmain][ducked]amix=inputs=2:duration=first:normalize=0,"
        f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,aresample=48000,atrim=0:{d}[{out_label}]",
    ])
