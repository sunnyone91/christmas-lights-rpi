#!/usr/bin/env python3
"""led_test.py - first-power-up test for WS2811 strings. Run: sudo python3 led_test.py 150"""
import sys, time
from rpi_ws281x import PixelStrip, Color, ws

N = int(sys.argv[1]) if len(sys.argv) > 1 else 150
strip = PixelStrip(N, 18, 800000, 10, False, 204, 0, ws.WS2811_STRIP_RGB)  # brightness 50/255 (~20%)
strip.begin()

def fill(c):
    for i in range(N):
        strip.setPixelColor(i, c)
    strip.show()

try:
    print("1. First pixel RED, last pixel BLUE (checks the pixel count)")
    fill(0); strip.setPixelColor(0, Color(255, 0, 0)); strip.setPixelColor(N - 1, Color(0, 0, 255)); strip.show()
    input("   Press Enter...")
    for name, c in (("RED", Color(255, 0, 0)), ("GREEN", Color(0, 255, 0)), ("BLUE", Color(0, 0, 255))):
        print(f"2. All {name} (if red/green swap, use GRB)")
        fill(c); time.sleep(2)
    print("3. One white dot runs along the string - watch for pixels that skip or stay dark")
    for i in range(N):
        fill(0); strip.setPixelColor(i, Color(255, 255, 255)); strip.show(); time.sleep(0.05)
    print("4. All WHITE at 20% - check the far end is white, not orange")
    fill(Color(255, 255, 255))
    input("   Measure the voltage at the last pixel, then press Enter to finish...")
finally:
    fill(0)
