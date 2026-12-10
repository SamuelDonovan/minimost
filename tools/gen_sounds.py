#!/usr/bin/env python3
"""Generate MiniMost's notification and call sounds from scratch.

Every sound the app plays is synthesised here rather than sourced from a sample
library.  That is a licensing decision as much as an aesthetic one: the output
is original work with no third party's terms attached to it, so MiniMost can be
redistributed — commercially or otherwise — without tracking attribution for a
handful of UI blips.  It is also reproducible — the output is byte-identical
across runs — so to retune a sound you edit its recipe function (they are all
registered in :data:`SOUNDS`) and re-run this script, rather than hunting for a
replacement file.

Usage::

    pip install numpy          # not a runtime dependency — only needed here
    python3 tools/gen_sounds.py

Requires ``ffmpeg`` on ``PATH`` for the WAV → MP3 encode.

Design notes
------------
The sounds are additive synthesis: a handful of sine partials per note, each
with its own amplitude and its own decay rate.  Partials that die away faster
than the fundamental are what make the ear hear a struck object rather than a
beep, and the exact ratios are what separate "wooden" from "metallic" — see
:data:`MARIMBA` and :data:`BELL`.

The two ring sounds loop in the browser (``audio.loop = true``), and every MP3
carries around 26 ms of encoder padding that ``<audio loop>`` does not splice
out.  So the loops are built to *start and end in silence*, with the phrase
decayed and faded to zero well before the seam: the gap lands in silence and
cannot be heard.  (A circular convolution would make the tail wrap around
perfectly, but only for a format that loops gaplessly — which MP3 is not.)

Every sound is faded out over its last few tens of milliseconds for the same
reason a note is faded *in*: cutting a waveform off mid-decay is a step change,
and a step change is a click.

The new-message sound is user-selectable, so it is not one recipe but a set of
them — :data:`NOTIFICATION_SOUNDS`, written to ``static/notifications/`` along
with a ``sounds.json`` index that the settings picker is rendered from.  Peak
level says little about how loud a short blip *sounds* next to a ringing bell,
so every choice after the first is matched to the default's momentary loudness
(see :func:`match_loudness`): switching sounds should change the character of
the alert, not its volume.
"""

import functools
import json
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

SR = 44100
OUT_DIR = Path(__file__).resolve().parent.parent / "src" / "minimost" / "static"
NOTIFICATION_DIR = OUT_DIR / "notifications"

# Nothing above this is worth encoding: it is inaudible to most adults and only
# costs bitrate (and risks aliasing for the highest partials of the top notes).
MAX_PARTIAL_HZ = 17000

# ── Timbres ───────────────────────────────────────────────────────────────────
# (frequency ratio, amplitude, decay multiplier) per partial.

# A struck marimba bar is tuned so its overtones land near 4x and 10x the
# fundamental — far from the small-integer harmonics of a string — and they die
# away much faster than it does.  That combination is the "wooden" sound.
MARIMBA = (
    (1.00, 1.00, 1.00),
    (3.95, 0.30, 0.42),
    (9.80, 0.10, 0.22),
)

# A soft mallet on a small bell: a nearly-harmonic stack with a slightly
# stretched top and one inharmonic partial at 2.76x for the metallic shimmer.
BELL = (
    (1.00, 1.00, 1.00),
    (2.00, 0.40, 0.72),
    (2.76, 0.16, 0.45),
    (4.07, 0.11, 0.34),
    (5.93, 0.05, 0.22),
)

# Rounded and flute-like — a fundamental with only a whisper of harmonics above
# it.  Used where the sound has to sit politely under whatever else is going on.
SOFT = (
    (1.00, 1.00, 1.00),
    (2.00, 0.13, 0.60),
    (3.00, 0.04, 0.40),
)

# Kalimba tine: a strong fundamental and one bright, short-lived overtone near
# 6x — the "plink" — over a faint octave.
KALIMBA = (
    (1.00, 1.00, 1.00),
    (5.92, 0.18, 0.18),
    (2.00, 0.06, 0.50),
)

# Struck glass: widely spaced inharmonic partials that ring nearly as long as
# the fundamental, which is what reads as glassy rather than metallic.
GLASS = (
    (1.00, 1.00, 1.00),
    (2.32, 0.28, 0.65),
    (4.25, 0.14, 0.42),
    (6.63, 0.06, 0.28),
)

# Vibraphone bar: like the marimba's 4x/10x tuning, but with a weaker, longer
# fundamental bloom — paired with :func:`tremolo` for the motor-driven pulse.
VIBES = (
    (1.00, 1.00, 1.00),
    (4.00, 0.22, 0.45),
    (10.00, 0.04, 0.20),
)

# Steel pan: a near-harmonic stack with a slightly sharp 4th and 5th partial.
STEEL = (
    (1.00, 1.00, 1.00),
    (2.00, 0.45, 0.70),
    (3.00, 0.22, 0.50),
    (4.02, 0.12, 0.35),
    (5.10, 0.05, 0.25),
)

# Hollow wood: inharmonic and very short — almost all attack.
WOOD = (
    (1.00, 1.00, 1.00),
    (2.57, 0.45, 0.50),
    (4.12, 0.20, 0.35),
)

# Plucked string: a full harmonic series, each overtone quieter and quicker to
# fade than the one below, so the note starts bright and mellows.
PLUCK = (
    (1.00, 1.00, 1.00),
    (2.00, 0.50, 0.70),
    (3.00, 0.30, 0.52),
    (4.00, 0.18, 0.42),
    (5.00, 0.10, 0.34),
    (6.00, 0.06, 0.28),
)

# Xylophone bar: rosewood tuned so its first overtone sits a twelfth up (3x),
# brighter and drier than the marimba's 4x.
XYLO = (
    (1.00, 1.00, 1.00),
    (3.00, 0.32, 0.32),
    (6.10, 0.10, 0.18),
)

# Hand drum: the inharmonic mode ratios of a circular membrane.
DRUM = (
    (1.00, 1.00, 1.00),
    (1.59, 0.45, 0.50),
    (2.14, 0.25, 0.35),
    (2.65, 0.12, 0.25),
)

# A softened square wave: odd harmonics only, at 1/n — the buzzy tone of old
# game consoles and pagers.
SQUARE = (
    (1.00, 1.00, 1.00),
    (3.00, 0.33, 1.00),
    (5.00, 0.20, 1.00),
    (7.00, 0.14, 1.00),
    (9.00, 0.11, 1.00),
)


def hz(midi):
    """Return the frequency of a MIDI note number (69 = A4 = 440 Hz)."""
    return 440.0 * 2.0 ** ((midi - 69) / 12.0)


def _partial_phases(count):
    """Deterministic, spread-out starting phases for a note's partials.

    Starting every partial at phase 0 stacks their peaks into one loud sample at
    the attack, which both wastes headroom and adds an audible click.
    """
    return [(i * 2.399963) % (2 * np.pi) for i in range(count)]


def struck(freq, dur, timbre, decay, attack=0.004, amp=1.0):
    """Synthesise one struck note (exponential per-partial decay)."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    phases = _partial_phases(len(timbre))
    for (ratio, p_amp, p_decay), phase in zip(timbre, phases):
        if freq * ratio > MAX_PARTIAL_HZ:
            continue
        out += (
            p_amp
            * np.sin(2 * np.pi * freq * ratio * t + phase)
            * np.exp(-t / (decay * p_decay))
        )
    # A raised-cosine attack instead of a hard start: the discontinuity of
    # switching a waveform on is heard as a click.
    a = max(1, int(attack * SR))
    out[:a] *= 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, a))
    return out * amp


def sustained(freq, dur, timbre, fade=0.045, amp=1.0):
    """Synthesise one held note that fades in and out (a ringback-style pulse)."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    phases = _partial_phases(len(timbre))
    for (ratio, p_amp, _), phase in zip(timbre, phases):
        if freq * ratio > MAX_PARTIAL_HZ:
            continue
        out += p_amp * np.sin(2 * np.pi * freq * ratio * t + phase)
    f = max(1, int(fade * SR))
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, f))
    out[:f] *= ramp
    out[-f:] *= ramp[::-1]
    return out * amp


def glide(f_start, f_end, dur, decay, timbre=SOFT, attack=0.003, amp=1.0):
    """Synthesise a decaying note whose pitch sweeps exponentially.

    The phase is the closed-form integral of the swept frequency, so the sweep
    is smooth — stepping a frequency sample by sample would alias.
    """
    n = int(dur * SR)
    t = np.arange(n) / SR
    rate = np.log(f_end / f_start) / dur
    base_phase = 2 * np.pi * f_start * np.expm1(rate * t) / rate
    out = np.zeros(n)
    phases = _partial_phases(len(timbre))
    for (ratio, p_amp, p_decay), phase in zip(timbre, phases):
        if max(f_start, f_end) * ratio > MAX_PARTIAL_HZ:
            continue
        out += (
            p_amp * np.sin(ratio * base_phase + phase) * np.exp(-t / (decay * p_decay))
        )
    a = max(1, int(attack * SR))
    out[:a] *= 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, a))
    return out * amp


def tremolo(x, rate, depth):
    """Pulse the amplitude of *x* at *rate* Hz, dipping by *depth* (0-1)."""
    t = np.arange(len(x)) / SR
    return x * (1.0 - depth * (0.5 - 0.5 * np.cos(2 * np.pi * rate * t)))


def _impulse_response(tail, predelay=0.018, seed=7):
    """A small synthetic room: decaying noise, damped at the top end."""
    rng = np.random.default_rng(seed)
    n = int(tail * SR)
    t = np.arange(n) / SR
    ir = rng.normal(0.0, 1.0, n) * np.exp(-t / (tail / 4.5))
    # Smooth the noise to roll off the highs, so the tail sits behind the note
    # as room rather than in front of it as hiss.
    ir = np.convolve(ir, np.ones(24) / 24, mode="same")
    ir[: int(predelay * SR)] = 0.0
    energy = np.sqrt((ir**2).sum())
    return ir / energy if energy else ir


def reverb(x, wet, tail):
    """Mix a reverb tail into *x*, keeping the buffer length unchanged."""
    ir = _impulse_response(tail)
    y = np.convolve(x, ir)[: len(x)]
    out = np.zeros(len(x))
    out[: len(y)] = y
    return x + wet * out


def mix(dest, sig, at):
    """Add *sig* into *dest* starting at *at* seconds, truncating any overhang."""
    i = int(at * SR)
    end = min(len(dest), i + len(sig))
    if end > i:
        dest[i:end] += sig[: end - i]


def fade_out(x, seconds):
    """Ramp the tail to silence so the file cannot end on a step change."""
    n = min(len(x), max(1, int(seconds * SR)))
    x[-n:] *= 0.5 + 0.5 * np.cos(np.linspace(0.0, np.pi, n))
    return x


def normalise(x, peak):
    """Scale to an absolute peak, so each sound's loudness is set deliberately."""
    m = np.abs(x).max()
    return x * (peak / m) if m else x


def momentary_rms(x, window=0.4):
    """RMS of the loudest *window*-second stretch of *x*.

    A crude stand-in for momentary loudness (EBU R 128 uses the same 400 ms
    window): it tracks what the ear hears far better than the peak does, which
    a single sharp transient can set on its own.
    """
    n = int(window * SR)
    sq = x**2
    if len(sq) <= n:
        return float(np.sqrt(sq.mean()))
    return float(np.sqrt(np.convolve(sq, np.ones(n) / n, mode="valid").max()))


def match_loudness(x, target, max_peak=0.95):
    """Scale *x* to a momentary RMS of *target*, never letting it peak above *max_peak*."""
    level = momentary_rms(x)
    if level:
        x = x * (target / level)
    peak = np.abs(x).max()
    return x * (max_peak / peak) if peak > max_peak else x


# ── Recipes ───────────────────────────────────────────────────────────────────
# Each builder returns a mono float array in [-1, 1].  The peak each one
# normalises to *is* its playback level — the client plays these files at the
# default volume of 1.0, so the relative loudness of the whole set is decided
# here and nowhere else.  Roughly: the incoming ring has to carry across a room,
# a new message should be noticeable, and the in-call cues should not startle
# anyone who is mid-sentence.


def receiving_call():
    """Incoming call: a warm bell arpeggio, twice per loop.

    The second phrase is placed so its tail has decayed to near nothing by the
    time the fade reaches the end of the buffer — the loop has to seam in
    silence, so the ringing has to be finished before it gets there.
    """
    buf = np.zeros(int(4.20 * SR))
    for start in (0.12, 2.05):
        for i, note in enumerate((69, 73, 76, 81)):  # A4 C#5 E5 A5
            amp = 0.95 if i < 3 else 1.0
            mix(buf, struck(hz(note), 1.5, BELL, 0.38, amp=amp), start + i * 0.13)
    return normalise(fade_out(reverb(buf, wet=0.20, tail=0.6), 0.30), 0.80)


def calling():
    """Outgoing call: a soft double ringback pulse, then a long wait.

    Among the quietest of the set — it repeats in your ear for up to thirty
    seconds while the other end decides whether to pick up, so it only has to
    say "still trying", not demand attention.
    """
    buf = np.zeros(int(4.00 * SR))
    for start in (0.20, 0.80):
        mix(buf, sustained(hz(69), 0.34, SOFT, amp=0.9), start)  # A4
        mix(buf, sustained(hz(76), 0.34, SOFT, amp=0.35), start)  # E5
    return normalise(fade_out(reverb(buf, wet=0.16, tail=0.6), 0.20), 0.34)


def call_accepted():
    """Someone answered: a rising perfect fifth."""
    buf = np.zeros(int(1.20 * SR))
    mix(buf, struck(hz(74), 1.15, BELL, 0.28, amp=0.85), 0.00)  # D5
    mix(buf, struck(hz(81), 1.05, BELL, 0.30, amp=1.00), 0.10)  # A5
    return normalise(fade_out(reverb(buf, wet=0.16, tail=0.45), 0.15), 0.42)


def hang_up():
    """Call over: the same shape as the answer tone, falling instead of rising."""
    buf = np.zeros(int(1.20 * SR))
    mix(buf, struck(hz(81), 1.15, BELL, 0.28, amp=0.85), 0.00)  # A5
    mix(buf, struck(hz(74), 1.05, BELL, 0.32, amp=0.90), 0.10)  # D5
    return normalise(fade_out(reverb(buf, wet=0.16, tail=0.45), 0.15), 0.38)


def left_call():
    """Someone else left: a soft descending blip, quiet enough to ignore."""
    buf = np.zeros(int(0.75 * SR))
    mix(buf, struck(hz(76), 0.70, SOFT, 0.16, amp=0.9), 0.00)  # E5
    mix(buf, struck(hz(71), 0.68, SOFT, 0.18, amp=0.7), 0.06)  # B4
    return normalise(fade_out(reverb(buf, wet=0.11, tail=0.30), 0.12), 0.26)


SOUNDS = {
    "receiving_call": receiving_call,
    "calling": calling,
    "call_accepted": call_accepted,
    "hang_up": hang_up,
    "left_call": left_call,
}


# ── New-message sounds ────────────────────────────────────────────────────────
# One of these plays for every incoming message, so each is short (well under
# two seconds), starts on its attack with no lead-in, and is levelled to match
# the default.  Only the default sets an absolute peak; the rest go through
# :func:`_alert` so the whole picker plays at one loudness.


def marimba():
    """The default: a quick two-note marimba ding, up a perfect fifth."""
    buf = np.zeros(int(1.10 * SR))
    mix(buf, struck(hz(88), 1.05, MARIMBA, 0.30, amp=0.95), 0.000)  # E6
    mix(buf, struck(hz(95), 0.95, MARIMBA, 0.26, amp=0.72), 0.075)  # B6
    return normalise(fade_out(reverb(buf, wet=0.13, tail=0.40), 0.12), 0.62)


@functools.lru_cache(maxsize=1)
def _alert_loudness():
    return momentary_rms(marimba())


def _alert(buf, wet=0.14, tail=0.45, fade=0.12):
    """Finish a new-message sound: room, a click-free tail, the default's level."""
    out = fade_out(reverb(buf, wet=wet, tail=tail), fade)
    return match_loudness(out, _alert_loudness())


def _notes(timbre, decay, notes, dur=1.0, length=1.2, **kw):
    """Mix ``(midi, start, amp)`` struck notes into a buffer of *length* seconds."""
    buf = np.zeros(int(length * SR))
    for note, start, amp in notes:
        mix(buf, struck(hz(note), dur, timbre, decay, amp=amp, **kw), start)
    return buf


def arpeggio():
    """A fast rising C major arpeggio on marimba."""
    notes = [(m, i * 0.06, 0.9) for i, m in enumerate((84, 88, 91, 96))]
    return _alert(_notes(MARIMBA, 0.22, notes, length=1.0), wet=0.12)


def bloom():
    """A soft C major chord that swells in and fades away."""
    buf = np.zeros(int(1.0 * SR))
    for note, amp in ((72, 1.0), (79, 0.7), (88, 0.45)):  # C5 G5 E6
        mix(buf, sustained(hz(note), 0.75, SOFT, fade=0.25, amp=amp), 0.0)
    return _alert(buf, wet=0.22, tail=0.6, fade=0.15)


def bubbles():
    """Three rising bloops, each a little higher than the last."""
    buf = np.zeros(int(0.7 * SR))
    for i, (lo, hi) in enumerate(((500, 1100), (650, 1400), (850, 1800))):
        mix(buf, glide(lo, hi, 0.16, 0.04, amp=0.9), i * 0.09)
    return _alert(buf, wet=0.12, tail=0.3, fade=0.08)


def cascade():
    """Four glass notes tumbling down an A major chord."""
    notes = [(m, i * 0.07, 0.85) for i, m in enumerate((100, 97, 93, 88))]
    return _alert(_notes(GLASS, 0.25, notes, length=1.1), wet=0.18)


def chime():
    """A small bell rising a major third, C6 → E6."""
    notes = [(84, 0.0, 0.9), (88, 0.09, 1.0)]
    return _alert(_notes(BELL, 0.35, notes, dur=1.2, length=1.3), wet=0.18, tail=0.5)


def doorbell():
    """A slow ding-dong, falling a major third: E5 → C5."""
    notes = [(76, 0.0, 1.0), (72, 0.38, 0.95)]
    return _alert(_notes(BELL, 0.45, notes, dur=1.2, length=1.6), wet=0.2, tail=0.6)


def droplet():
    """A single water-drop bloop: a quick upward pitch sweep."""
    buf = np.zeros(int(0.6 * SR))
    mix(buf, glide(700, 1600, 0.18, 0.05), 0.0)
    return _alert(buf, wet=0.2, tail=0.4, fade=0.1)


def glass():
    """One struck wine glass, A6, with a faint E7 above it."""
    notes = [(93, 0.0, 1.0), (100, 0.0, 0.22)]
    return _alert(_notes(GLASS, 0.45, notes, dur=1.2, length=1.3), wet=0.16)


def harp():
    """A quick upward harp glissando across a C major pentatonic scale."""
    notes = [(m, i * 0.045, 0.85) for i, m in enumerate((72, 74, 76, 79, 81, 84))]
    return _alert(_notes(PLUCK, 0.35, notes, length=1.3), wet=0.2, tail=0.55)


def kalimba():
    """Three plinked kalimba tines up a G major triad."""
    notes = [(79, 0.0, 1.0), (83, 0.08, 0.85), (86, 0.16, 0.8)]
    return _alert(_notes(KALIMBA, 0.35, notes, length=1.2), wet=0.15)


def ping():
    """One soft, pure high ping on A6."""
    return _alert(_notes(SOFT, 0.18, [(93, 0.0, 1.0)], dur=0.6, length=0.7), wet=0.18)


def pluck():
    """A plucked string jumping up an octave, A5 → A6."""
    notes = [(81, 0.0, 1.0), (93, 0.07, 0.8)]
    return _alert(_notes(PLUCK, 0.22, notes, dur=0.85, length=0.9), wet=0.12)


def pop():
    """A short, round pop: a fast downward pitch drop."""
    buf = np.zeros(int(0.35 * SR))
    mix(buf, glide(900, 300, 0.14, 0.045), 0.0)
    return _alert(buf, wet=0.08, tail=0.2, fade=0.06)


def steel_drum():
    """Two steel-pan notes up a fifth, D6 → A6."""
    notes = [(86, 0.0, 1.0), (93, 0.11, 0.85)]
    return _alert(_notes(STEEL, 0.3, notes, length=1.1), wet=0.14)


def tingsha():
    """Two small cymbals a hair out of tune, so the ring shimmers as it fades."""
    buf = np.zeros(int(1.8 * SR))
    for freq in (hz(91), hz(91) + 4.0):  # G6, and G6 beating at 4 Hz
        mix(buf, struck(freq, 1.75, BELL, 0.6, amp=0.6), 0.0)
    return _alert(buf, wet=0.2, tail=0.6, fade=0.3)


def trill():
    """A rapid marimba trill between D6 and E6."""
    notes = [(86 + 2 * (i % 2), i * 0.055, 0.85) for i in range(6)]
    return _alert(_notes(MARIMBA, 0.1, notes, dur=0.5, length=0.8), wet=0.1)


def twinkle():
    """Three tiny, very high bell notes: C7, G7, E7."""
    notes = [(96, 0.0, 0.8), (103, 0.07, 0.6), (100, 0.14, 0.7)]
    return _alert(_notes(BELL, 0.2, notes, dur=0.8, length=0.9), wet=0.2)


def vibes():
    """A rolled Fmaj7 chord on vibraphone, with its tremolo pulse."""
    notes = [(m, i * 0.02, 0.8) for i, m in enumerate((77, 81, 84, 88))]
    buf = _notes(VIBES, 0.6, notes, dur=1.5, length=1.6)
    return _alert(tremolo(buf, 5.5, 0.3), wet=0.18, tail=0.55, fade=0.2)


def woodblock():
    """A knock-knock on a hollow wood block."""
    notes = [(88, 0.0, 1.0), (88, 0.12, 0.9)]
    return _alert(_notes(WOOD, 0.06, notes, dur=0.3, length=0.5), wet=0.12, tail=0.3)


def bongos():
    """Two hand-drum hits, high then low, each dipping slightly in pitch."""
    buf = np.zeros(int(0.6 * SR))
    mix(buf, glide(420, 380, 0.3, 0.07, timbre=DRUM), 0.0)
    mix(buf, glide(300, 270, 0.3, 0.08, timbre=DRUM, amp=0.95), 0.13)
    return _alert(buf, wet=0.1, tail=0.3, fade=0.08)


def chirp():
    """Two quick rising bird chirps."""
    buf = np.zeros(int(0.5 * SR))
    for start in (0.0, 0.14):
        mix(buf, glide(1500, 2200, 0.12, 0.08), start)
    return _alert(buf, wet=0.15, tail=0.35, fade=0.08)


def cuckoo():
    """A two-note cuckoo call, falling a major third: E6 → C6."""
    buf = np.zeros(int(0.8 * SR))
    mix(buf, sustained(hz(88), 0.18, SOFT, fade=0.03), 0.0)
    mix(buf, sustained(hz(84), 0.26, SOFT, fade=0.04, amp=0.9), 0.25)
    return _alert(buf, wet=0.18, tail=0.45)


def echo():
    """One bell note answered by two fading echoes."""
    notes = [(88, 0.0, 1.0), (88, 0.18, 0.45), (88, 0.36, 0.2)]
    return _alert(_notes(BELL, 0.15, notes, dur=0.6, length=1.0), wet=0.15)


def knock():
    """Three low knocks on a wooden door."""
    notes = [(64, i * 0.11, 1.0 - 0.1 * i) for i in range(3)]
    return _alert(_notes(WOOD, 0.05, notes, dur=0.3, length=0.6), wet=0.15, tail=0.3)


def music_box():
    """A tiny wind-up music box phrase: G6 C7 E7 D7."""
    notes = [(m, i * 0.09, 0.85) for i, m in enumerate((91, 96, 100, 98))]
    return _alert(_notes(KALIMBA, 0.3, notes, length=1.2), wet=0.2, tail=0.5)


def retro():
    """Two square-wave beeps up a fifth, like an old handheld console."""
    buf = np.zeros(int(0.35 * SR))
    mix(buf, sustained(hz(84), 0.08, SQUARE, fade=0.008), 0.0)  # C6
    mix(buf, sustained(hz(91), 0.11, SQUARE, fade=0.01), 0.09)  # G6
    return _alert(buf, wet=0.05, tail=0.2, fade=0.04)


def rise():
    """A smooth upward sweep across an octave and a half."""
    buf = np.zeros(int(0.7 * SR))
    mix(buf, glide(400, 1200, 0.5, 0.25, attack=0.02), 0.0)
    return _alert(buf, wet=0.18, tail=0.4)


def sonar():
    """A single sonar ping that rings out into a long, hollow tail."""
    buf = np.zeros(int(1.6 * SR))
    mix(buf, glide(1180, 1120, 1.3, 0.3), 0.0)
    return _alert(buf, wet=0.4, tail=1.0, fade=0.25)


def xylophone():
    """Two bright xylophone strikes falling a fourth: C7 → G6."""
    notes = [(96, 0.0, 1.0), (91, 0.08, 0.9)]
    return _alert(_notes(XYLO, 0.12, notes, dur=0.7, length=0.8), wet=0.1)


# Shown in this order in the settings picker: the default first (so existing
# users hear no change), then alphabetical.  The key is the file stem and the
# value saved in each browser, so renaming a key orphans that choice — the
# client falls back to the default — whereas the label can change freely.
NOTIFICATION_SOUNDS = {
    "marimba": ("Marimba", marimba),
    "arpeggio": ("Arpeggio", arpeggio),
    "bloom": ("Bloom", bloom),
    "bongos": ("Bongos", bongos),
    "bubbles": ("Bubbles", bubbles),
    "cascade": ("Cascade", cascade),
    "chime": ("Chime", chime),
    "chirp": ("Chirp", chirp),
    "cuckoo": ("Cuckoo", cuckoo),
    "doorbell": ("Doorbell", doorbell),
    "droplet": ("Droplet", droplet),
    "echo": ("Echo", echo),
    "glass": ("Glass", glass),
    "harp": ("Harp", harp),
    "kalimba": ("Kalimba", kalimba),
    "knock": ("Knock", knock),
    "music_box": ("Music Box", music_box),
    "ping": ("Ping", ping),
    "pluck": ("Pluck", pluck),
    "pop": ("Pop", pop),
    "retro": ("Retro", retro),
    "rise": ("Rise", rise),
    "sonar": ("Sonar", sonar),
    "steel_drum": ("Steel Drum", steel_drum),
    "tingsha": ("Tingsha", tingsha),
    "trill": ("Trill", trill),
    "twinkle": ("Twinkle", twinkle),
    "vibes": ("Vibes", vibes),
    "woodblock": ("Woodblock", woodblock),
    "xylophone": ("Xylophone", xylophone),
}


# ── Output ────────────────────────────────────────────────────────────────────


def write_wav(path, samples):
    """Write a mono 16-bit WAV, clipping anything that overshot."""
    pcm = np.clip(samples, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(SR)
        fh.writeframes(pcm.tobytes())


def encode_mp3(wav_path, mp3_path):
    """Encode to mono 96 kbps MP3 — transparent for sounds this short."""
    # Fixed argv, no shell: nothing here is caller-controlled.
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(wav_path),
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "96k",
            "-ac",
            "1",
            str(mp3_path),
        ],
        check=True,
    )


def main():
    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg is required to encode the MP3s but was not found on PATH")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    NOTIFICATION_DIR.mkdir(parents=True, exist_ok=True)
    for name, build in SOUNDS.items():
        _render(OUT_DIR, name, build)
    for name, (_label, build) in NOTIFICATION_SOUNDS.items():
        _render(NOTIFICATION_DIR, name, build)
    # The index the server renders the settings picker from: the order here is
    # the order shown, and the first entry is the default.
    index = [{"id": k, "name": label} for k, (label, _) in NOTIFICATION_SOUNDS.items()]
    (NOTIFICATION_DIR / "sounds.json").write_text(json.dumps(index, indent=2) + "\n")


def _render(out_dir, name, build):
    """Build one sound, encode it to ``<out_dir>/<name>.mp3`` and report it."""
    samples = build()
    wav_path = out_dir / f"{name}.wav"
    mp3_path = out_dir / f"{name}.mp3"
    write_wav(wav_path, samples)
    encode_mp3(wav_path, mp3_path)
    wav_path.unlink()
    print(
        f"{mp3_path.relative_to(OUT_DIR)!s:34s} {len(samples) / SR:4.2f}s "
        f"{mp3_path.stat().st_size / 1024:6.1f} KiB"
    )


if __name__ == "__main__":
    main()
