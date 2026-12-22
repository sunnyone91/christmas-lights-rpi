import time
from rpi_ws281x import PixelStrip, Color, ws

NUM_LEDS = 2
strip = PixelStrip(NUM_LEDS, 18, 800000, 10, False, 128, 0, ws.WS2811_STRIP_RGB)
strip.begin()

def fill(c):
    for i in range(NUM_LEDS):
        strip.setPixelColor(i, c)
    strip.show()

def wheel(pos):
    if pos < 85:  return Color(255 - pos * 3, pos * 3, 0)
    if pos < 170: pos -= 85;  return Color(0, 255 - pos * 3, pos * 3)
    pos -= 170;   return Color(pos * 3, 0, 255 - pos * 3)

try:
    for name, c in [("red", Color(255,0,0)), ("green", Color(0,255,0)), ("blue", Color(0,0,255))]:
        print(name); fill(c); time.sleep(1)
    while True:  # rainbow
        for j in range(256):
            for i in range(NUM_LEDS):
                strip.setPixelColor(i, wheel((i * 40 + j) & 255))
            strip.show(); time.sleep(0.02)
except KeyboardInterrupt:
    fill(Color(0, 0, 0))

