#!/usr/bin/env python3
"""tree_music.py - your four tree patterns, moving on the beat of the music.

Run:    sudo .venv/bin/python tree_music.py
Debug:  sudo .venv/bin/python tree_music.py --debug      (prints tempo, loudness and beats)
No mic: sudo .venv/bin/python tree_music.py --no-music   (patterns on their own timers)

Needs tree_audio.py in the same folder (all the listening settings are there).
With music playing the patterns move on the beat; it takes ~5 s to lock on to a song.
With no beat for a few seconds they fall back to the original timed behaviour.
"""
import random, signal, sys, time
from rpi_ws281x import PixelStrip, Color, ws
from tree_audio import Audio   # music settings live in tree_audio.py

NUM_LEDS = 148
PIN = 18            # change to 12 if you move the data wire later
BRIGHTNESS = 128    # 0-255
SECONDS_PER_PATTERN = 15
MUSIC_SYNC = True   # False = ignore the mic: patterns run on their own timers (same as --no-music)


strip = PixelStrip(NUM_LEDS, PIN, 800000, 10, False, BRIGHTNESS, 0, ws.WS2811_STRIP_RGB)
strip.begin()

RED   = (255, 0, 0)
GREEN = (0, 180, 0)
GOLD  = (255, 140, 0)
BLUE  = (0, 0, 255)
WARM  = (255, 180, 100)
OFF   = (0, 0, 0)

# warm "classic Christmas" tones for the warm pattern. Change CREAM and AMBER_GOLD to taste;
# WARM_WHITE is worked out as the point that looks exactly halfway between them.
CREAM      = (255, 140, 40)     # warm candle-light (RGB LEDs look white well before 255,255,255)
AMBER_GOLD = (255, 85, 0)       # deep amber

# LEDs don't look even when the numbers are: our eyes notice changes in dim light much more
# than in bright light. Mixing colours on this "as the eye sees it" scale makes every step
# look the same size.
GAMMA = 2.2

def to_eye(color):
    return [(v / 255.0) ** (1 / GAMMA) for v in color]

def from_eye(values):
    return tuple(int(round(255 * max(0.0, min(1.0, v)) ** GAMMA)) for v in values)

def blend(a, b, f):
    """Mix colour a into colour b (f = 0 -> a, 1 -> b), in even-looking steps."""
    return from_eye([x + (y - x) * f for x, y in zip(to_eye(a), to_eye(b))])

WARM_WHITE = blend(CREAM, AMBER_GOLD, 0.5)
WARM_IDLE_SECONDS = 4.0          # with no music: seconds per colour glide (higher = slower)

# The colours the warm pattern steps through, one step per beat, then round again.
# Two colours = a simple one-two swing that fits 4/4 music (two swings per bar).
# Other options:  [CREAM, WARM_WHITE, AMBER_GOLD, WARM_WHITE]   (one cycle per bar, 3 tones)
WARM_SEQUENCE = [CREAM, AMBER_GOLD]
PALETTE = [RED, GREEN, GOLD, BLUE, WARM]

# Twinkle: each beat lights a new random set of LEDs in festive colours, like fairy lights.
TWINKLE_COLOURS = [RED, GREEN, GOLD, WARM_WHITE, BLUE]
TWINKLE_FRACTION = 0.25          # share of the string lit on each beat


class NoMusic:
    """Stands in for the mic when music sync is off: never any beats."""
    beats, last_beat, level, period = 0, 0.0, 0.0, None
    def active(self):
        return False
    def close(self):
        pass

if MUSIC_SYNC and "--no-music" not in sys.argv:
    audio = Audio()
else:
    audio = NoMusic()
    print("Music sync is off - patterns run on their own timers")


def wait_for_beat(timeout):
    """Wait for the next beat. With no music, just wait `timeout` like before."""
    start, seen = time.time(), audio.beats
    while audio.beats == seen:
        if not audio.active() and time.time() - start >= timeout:
            return False
        time.sleep(0.005)
    return True


# --- patterns ---------------------------------------------------------------
def show(colors):
    for i, c in enumerate(colors):
        strip.setPixelColor(i, Color(*c))
    strip.show()

def alternate(duration):
    """Red/green swap on every beat."""
    end, flip = time.time() + duration, False
    while time.time() < end:
        show([RED if (i % 2 == 0) != flip else GREEN for i in range(NUM_LEDS)])
        flip = not flip
        wait_for_beat(0.6)

def multicolor(duration):
    """Palette steps along the string on every beat."""
    end, step = time.time() + duration, 0
    while time.time() < end:
        show([PALETTE[(i + step) % len(PALETTE)] for i in range(NUM_LEDS)])
        step += 1
        wait_for_beat(0.8)

def fill(color):
    """Whole tree one colour (works out the colour once, so it's quicker than show())."""
    c = Color(*color)
    for i in range(NUM_LEDS):
        strip.setPixelColor(i, c)
    strip.show()

def warm(duration):
    """Whole tree one warm colour, stepping through WARM_SEQUENCE (by default cream <-> gold,
    a one-two swing that fits 4/4). On every beat it starts gliding to the next colour. Each glide
    eases in and out and lasts almost the whole beat, so the colour flows continuously
    instead of jumping and stopping. With no music it glides slowly instead, one colour
    every WARM_IDLE_SECONDS."""
    end = time.time() + duration
    colours = WARM_SEQUENCE
    ci = 0
    current = start = target = colours[0]
    shown = None
    seen, changed_at, glide = audio.beats, time.time(), WARM_IDLE_SECONDS
    while time.time() < end:
        now = time.time()
        beat = audio.beats != seen
        seen = audio.beats
        if beat or (not audio.active() and now - changed_at >= WARM_IDLE_SECONDS):
            ci = (ci + 1) % len(colours)
            start, target, changed_at = current, colours[ci], now
            period = audio.period
            glide = 0.9 * period if (period and audio.active()) else WARM_IDLE_SECONDS
        f = min(1.0, (now - changed_at) / glide)
        f = f * f * (3 - 2 * f)                     # ease in and out (no sudden starts/stops)
        current = blend(start, target, f)
        if current != shown:                        # only redraw when the colour changed
            fill(current)
            shown = current
        time.sleep(0.015)

def twinkle(duration):
    """A random quarter of the tree lights up in festive colours on every beat;
    a fresh set replaces it each time, like fairy lights twinkling in the branches."""
    end = time.time() + duration
    lit = max(1, int(NUM_LEDS * TWINKLE_FRACTION))
    while time.time() < end:
        colours = [OFF] * NUM_LEDS
        for i in random.sample(range(NUM_LEDS), lit):
            colours[i] = random.choice(TWINKLE_COLOURS)
        show(colours)
        wait_for_beat(0.8)

PATTERNS = [alternate, multicolor, warm, twinkle]

def _stop(*_):
    raise KeyboardInterrupt        # "systemctl stop" turns the lights off just like Ctrl+C
signal.signal(signal.SIGTERM, _stop)

try:
    while True:
        for pattern in PATTERNS:
            pattern(SECONDS_PER_PATTERN)
except KeyboardInterrupt:
    fill(OFF)
    audio.close()
