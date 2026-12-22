#!/usr/bin/env python3
"""beat_color.py - the whole tree is one solid colour that changes on every beat.

A simple test of the beat detection: each beat = the next colour.
Run:    sudo .venv/bin/python beat_color.py
Debug:  sudo .venv/bin/python beat_color.py --debug   (prints loudness, delay and beats)
"""
import time
from rpi_ws281x import PixelStrip, Color, ws
from tree_audio import Audio   # music settings live in tree_audio.py

NUM_LEDS = 148
PIN = 18
BRIGHTNESS = 128    # 0-255


COLOURS = [(255, 0, 0), (0, 180, 0), (255, 140, 0), (0, 0, 255), (255, 180, 100)]  # red, green, gold, blue, warm

strip = PixelStrip(NUM_LEDS, PIN, 800000, 10, False, BRIGHTNESS, 0, ws.WS2811_STRIP_RGB)
strip.begin()


def fill(c):
    for i in range(NUM_LEDS):
        strip.setPixelColor(i, Color(*c))
    strip.show()


audio = Audio()
index, seen = 0, audio.beats
fill(COLOURS[index])
print("Play some music - the tree changes colour on each beat. Ctrl+C to stop.")
try:
    while True:
        if audio.beats != seen:
            seen = audio.beats
            index = (index + 1) % len(COLOURS)
            fill(COLOURS[index])
        time.sleep(0.005)
except KeyboardInterrupt:
    fill((0, 0, 0))
    audio.close()
