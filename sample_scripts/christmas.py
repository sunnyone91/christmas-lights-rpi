import time, random
from rpi_ws281x import PixelStrip, Color, ws

NUM_LEDS = 148
PIN = 18            # change to 12 if you move the data wire later
BRIGHTNESS = 128    # 0-255
SECONDS_PER_PATTERN = 15

strip = PixelStrip(NUM_LEDS, PIN, 800000, 10, False, BRIGHTNESS, 0, ws.WS2811_STRIP_RGB)
strip.begin()

RED   = (255, 0, 0)
GREEN = (0, 180, 0)
GOLD  = (255, 140, 0)
BLUE  = (0, 0, 255)
WARM  = (255, 180, 100)
OFF   = (0, 0, 0)
PALETTE = [RED, GREEN, GOLD, BLUE, WARM]

def show(colors):
    for i, c in enumerate(colors):
        strip.setPixelColor(i, Color(*c))
    strip.show()

def alternate(duration):
    end, flip = time.time() + duration, False
    while time.time() < end:
        show([RED if (i % 2 == 0) != flip else GREEN for i in range(NUM_LEDS)])
        flip = not flip
        time.sleep(0.6)

def multicolor(duration):
    end, step = time.time() + duration, 0
    while time.time() < end:
        show([PALETTE[(i + step) % len(PALETTE)] for i in range(NUM_LEDS)])
        step += 1
        time.sleep(0.8)

def twinkle(duration):
    end = time.time() + duration
    colors = [random.choice(PALETTE) for _ in range(NUM_LEDS)]
    while time.time() < end:
        if random.random() < 0.3:
            colors[random.randrange(NUM_LEDS)] = random.choice(PALETTE)
        show([OFF if random.random() < 0.25 else c for c in colors])
        time.sleep(random.uniform(0.1, 0.4))

def fade(duration):
    end = time.time() + duration
    while time.time() < end:
        for color in (RED, GREEN, GOLD):
            for level in list(range(0, 101, 4)) + list(range(100, -1, -4)):
                show([tuple(v * level // 100 for v in color)] * NUM_LEDS)
                time.sleep(0.02)

PATTERNS = [alternate, multicolor, twinkle, fade]

try:
    while True:
        for pattern in PATTERNS:
            pattern(SECONDS_PER_PATTERN)
except KeyboardInterrupt:
    show([OFF] * NUM_LEDS)

