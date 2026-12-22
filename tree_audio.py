"""tree_audio.py - listens to the USB mic, finds the song's tempo and flashes on the beat.
Shared by tree_music.py and beat_color.py (keep it in the same folder).

Test on a recording, no lights needed:
    python3 tree_audio.py test44.wav

How it works:
  1. Every ~32 ms it measures how much new sound arrived across all pitches
     (drums, claps, hi-hats, strums): the "rhythm curve".
  2. About once a second it works out the tempo: the beat length at which the last
     ~8 s of that curve best repeats itself (between MIN_BPM and MAX_BPM).
  3. A steady beat clock flashes at that tempo, lined up with the strongest hits and
     nudged back into step by each one. Needs ~3 s of music to lock on.
"""
import sys, time, threading
from collections import deque

import numpy as np

# --- settings -----------------------------------------------------------------
MIN_BPM = 60             # slowest beat allowed (1 per second)
MAX_BPM = 180            # fastest beat allowed (3 per second)
PREFERRED_BPM = 120      # a song can usually be counted at two speeds (every beat, or every
                         # other beat). 120 = balanced: suits most songs between ~70 and 170 BPM.
                         # Higher (140) = prefer every beat (livelier); lower (100) = calmer
BEAT_NUDGE = 0.25        # how strongly each drum hit pulls the beat into line (0 = never, 1 = jump)
# The rhythm is heard in three pitch ranges; the tracker follows whichever one repeats most
# clearly. Talking lives mostly in the middle range, so then the bass (kick drum) or the high
# range (hi-hats, cymbals) takes over.
RHYTHM_BANDS = [(30, 120),       # bass: kick drum
                (120, 4000),     # middle: snare body, claps, piano, strums (and speech)
                (4000, 7000)]    # high: hi-hats, cymbals, snare hiss
BAND_NAMES = ["bass", "middle", "high"]
MIN_CHANGE = 0.08        # a pitch range only counts if its sound changes at least this much
                         # (steady hum makes a tiny, perfectly regular ripple: ~0.04-0.06)
MIN_RHYTHM = 0.3         # start flashing when the sound repeats at least this clearly (0-1)
START_CHECKS = 5         # ...in this many checks in a row (half a second apart)
STOP_RHYTHM = 0.2        # stop when they repeat less than this. Your songs score 0.23-0.6,
                         # background noise ~0-0.15. Raise both if it flashes to noise
HOLD_SECONDS = 5         # ...for this long while the music is still playing: unclear patches
                         # (a busy or soft section) keep flashing at the last tempo meanwhile
REFIND_SECONDS = 20      # after losing the beat, re-find the same tempo quickly for this long

SILENCE_RMS = 1000       # quieter than this (averaged over ~0.5 s) counts as silence. A quiet
                         # room is ~70-250, your music 3000-10000; check with --debug
IDLE_SECONDS = 3         # no beat for this long -> patterns go back to their timers
SAMPLE_RATES = [44100, 48000, 16000]   # tried in this order (44100 ran best on your Pi)
DEBUG = "--debug" in sys.argv

ANALYSIS_RATE = 16000    # sound is filtered down to about this before analysis (less work)
STEP_SECONDS = 0.032     # analyse every ~32 ms
BUFFER_STEPS = 4         # mic delivers this many steps at once: bigger = fewer overflows (the flashes run
                         # on their own clock, so this only delays the listening, not the flashes)


def _tame(e, real):
    """Cap one-off spikes (so a single bang can't dominate the tempo), centre on zero, and
    set placeholder steps (sound that wasn't analysed) to zero so they count for nothing."""
    good = e[real]
    if len(good) > 10:
        k = int(0.98 * (len(good) - 1))
        e = np.minimum(e, np.partition(good, k)[k])        # 98th percentile, cheaply
    e = e - (good.mean() if len(good) else 0.0)
    return np.where(real, e, 0.0)


class Detector:
    """The analysis on its own. Feed it chunks of `self.hop` samples at `rate`."""

    def __init__(self, rate):
        self.rate = rate
        self.factor = max(1, int(round(rate / ANALYSIS_RATE)))      # 44100 -> 3
        self.arate = rate / self.factor
        self.ahop = int(round(self.arate * STEP_SECONDS))            # analysis samples per step
        self.hop = self.ahop * self.factor                           # mic samples per step

        # low-pass filter so down-sampling stays clean (no harsh artefacts)
        taps = 16 * self.factor + 1
        n = np.arange(taps) - taps // 2
        cutoff = 0.45 / self.factor
        fir = np.sinc(2 * cutoff * n) * 2 * cutoff * np.hamming(taps)
        self.fir = (fir / fir.sum()).astype(np.float32)
        # which input samples feed each kept output sample (computed once, used every step)
        self.ds_index = (np.arange(self.ahop)[:, None] * self.factor + np.arange(taps)[None, :])
        self.fir_rev = self.fir[::-1].copy()

        size = self.ahop * 2                                         # ~64 ms of sound
        self.window = np.hanning(size).astype(np.float32)
        freqs = np.fft.rfftfreq(size, 1.0 / self.arate)
        self.band = np.zeros(len(freqs), bool)
        for lo, hi in RHYTHM_BANDS:
            self.band |= (freqs >= lo) & (freqs <= min(hi, 0.45 * self.arate))
        # which of the kept pitches belong to which band (each band gets an equal say)
        kept = freqs[self.band]
        self.band_parts = [np.nonzero((kept >= lo) & (kept <= hi))[0] for lo, hi in RHYTHM_BANDS]
        self.band_parts = [p if len(p) else np.arange(1) for p in self.band_parts]

        self.beats = 0
        self.last_beat = 0.0
        self.level = 0.0
        self.rms = 0.0
        self.rms_short = 0.0         # loudness averaged over ~0.5 s (for the silence check)
        self.strength = 0.0
        self.peak_rms = 1.0
        # one rhythm curve per pitch range, last ~8 s each; self.use = the one being followed
        self.rhythms = [deque(maxlen=int(8.0 / STEP_SECONDS)) for _ in self.band_parts]
        self.real = deque(maxlen=int(8.0 / STEP_SECONDS))     # False = placeholder step
        self.use = 0
        self.period = None           # seconds per beat
        self.bpm = 0.0
        self.next_beat = None        # when the beat clock fires next
        self.steps_since_tempo = 0
        self.pending = 0
        self.strong = 0              # tempo checks in a row with a clear rhythm
        self.switch_to, self.switch_votes = None, 0
        self.stage = None            # which part of a spread-out tempo check runs next
        self.weak_since = None       # when the beat last stopped being clear (while flashing)
        self.last_period = None      # the tempo before the beat was lost, and when
        self.lost_at = -1e9
        self.refind = 0
        self.locked_at = 0.0         # when the current beat was found
        self.song_rms = 0.0          # typical loudness while the beat is clear
        self.rms_avg = 0.0           # loudness over the last second or so
        self.loud_since = None
        self.quiet_since = None
        self.pause = 0
        self.lock = threading.Lock()       # the beat clock is used from two threads
        self.reset()

    @property
    def rhythm(self):
        return self.rhythms[self.use]

    def reset(self):
        """Start the sound analysis afresh (the tempo and beat clock are kept)."""
        self.tail = np.zeros(len(self.fir) - 1, dtype=np.float32)
        self.buffer = np.zeros(len(self.window), dtype=np.float32)
        self.warmup = len(self.window) // self.ahop + 1
        self.prev_log = None

    def _downsample(self, x):
        if self.factor == 1:
            return x
        joined = np.concatenate((self.tail, x))
        self.tail = joined[-(len(self.fir) - 1):]
        # only compute the samples we keep (every `factor`-th): 3x less work than a full filter
        return joined[self.ds_index] @ self.fir_rev

    def glitch(self):
        """Some sound was lost. Pause analysis until the jump has left the sound window
        (~0.06 s), so the jump isn't mistaken for a drum hit. The beat clock keeps going."""
        self.pause = len(self.window) // self.ahop

    def feed(self, chunk):
        """Add sound to the analysis window without analysing it."""
        chunk = np.asarray(chunk, dtype=np.float32)
        if len(chunk) != self.hop:                     # odd-sized piece: fit it to one step
            chunk = np.resize(chunk, self.hop) if len(chunk) else np.zeros(self.hop, np.float32)
        x = self._downsample(chunk)
        self.buffer = np.concatenate((self.buffer[len(x):], x))
        return x

    def catch_up(self, chunk, now):
        """Add a step of sound without analysing it (when the Pi is busy, or just after
        lost sound). Keeps the sound and the beat timeline continuous."""
        self.feed(chunk)
        # a placeholder keeps the timeline correct; it's marked so it's left out of the maths
        for r in self.rhythms:
            r.append(float(np.median(np.array(r)[-30:])) if len(r) else 0.0)
        self.real.append(False)
        self.prev_log = None           # don't compare the next step across the gap
        self.steps_since_tempo += 1
        return self.tick(now)

    def tick(self, now):
        """Fire if the beat clock has reached the next beat. Called every step and also by
        the light loop, so flashes land on time even when the analysis is busy."""
        with self.lock:
            if (self.period is None or self.next_beat is None or self.quiet_since is not None
                    or now < self.next_beat - 0.004):
                return False
            self.next_beat += self.period
            while self.next_beat < now:                    # never fall behind
                self.next_beat += self.period
            self.beats += 1
            self.last_beat = now
            return True

    def process(self, chunk, now=None):
        """Analyse one chunk of mic samples; returns True on a beat.
        `now` is when this sound ended (defaults to the current time)."""
        now = time.time() if now is None else now
        if self.pause > 0:
            self.pause -= 1
            return self.catch_up(chunk, now)
        x = self.feed(chunk)

        x_mean = float(x.sum()) / len(x)
        self.rms = max(0.0, float(x @ x) / len(x) - x_mean * x_mean) ** 0.5   # ignores DC offset
        self.rms_short = 0.94 * self.rms_short + 0.06 * self.rms
        self.peak_rms = max(self.rms, self.peak_rms * 0.995, SILENCE_RMS)
        self.level = min(1.0, self.rms / self.peak_rms) if self.rms > SILENCE_RMS else 0.0

        frame = self.buffer - float(self.buffer.sum()) / len(self.buffer)
        spectrum = np.abs(np.fft.rfft(frame * self.window))[self.band]
        warming = self.warmup > 0
        self.warmup -= 1

        self._track(spectrum, warming, now)
        is_beat = self.tick(now)
        if DEBUG:
            self._debug_line(is_beat)
        return is_beat

    def _track(self, spectrum, warming, now):
        # 1. rhythm curve: how much new sound arrived across all pitches this step
        logspec = np.log1p(spectrum * 0.01)
        rise = None
        if self.prev_log is not None and not warming:
            rise = np.maximum(logspec - self.prev_log, 0.0)
        self.prev_log = logspec
        for j, part in enumerate(self.band_parts):           # new sound in each pitch range
            self.rhythms[j].append(0.0 if rise is None else float(rise[part].mean()))
        self.real.append(rise is not None)
        self.strength = self.rhythm[-1]

        # silence: no flashes; after 1.5 s of it, forget the tempo so the next song starts fresh
        if self.rms_short <= SILENCE_RMS:
            self.prev_log = None           # the first sound after silence isn't a "hit"
            if self.quiet_since is None:
                self.quiet_since = now
            if now - self.quiet_since > 1.5:
                self.loud_since = None
                with self.lock:
                    self.period = self.next_beat = None
                self.last_period = None            # silence = new song next: start fresh
                self.weak_since = None
                for r in self.rhythms:
                    r.clear()
                self.real.clear()
                self.stage = None
            return
        self.quiet_since = None
        if self.loud_since is None:
            self.loud_since = now
        self.rms_avg = 0.97 * self.rms_avg + 0.03 * self.rms
        if self.period is not None and self.weak_since is None:
            self.song_rms = 0.995 * self.song_rms + 0.005 * self.rms if self.song_rms else self.rms

        # 2. tempo: re-check every half second
        self.steps_since_tempo += 1
        enough = len(self.rhythm) * STEP_SECONDS >= 3.0 and now - self.loud_since >= 2.5
        if self.stage is not None:
            self._tempo_stage(now)          # the check is spread over a few steps (less work each)
        elif enough and self.steps_since_tempo >= int(0.5 / STEP_SECONDS):
            self.steps_since_tempo = 0
            self.stage = 0
            self._tempo_stage(now)
        if self.period is None:
            return

        # 3. nudge the beat clock towards a strong hit near where a beat is expected
        r = self.rhythm
        real = self.real
        if (self.weak_since is None and len(r) >= 3 and real[-1] and real[-2] and real[-3]
                and r[-2] > r[-3] and r[-2] >= r[-1]):                 # a real peak, one step ago
            recent = np.array(r)[-int(3.0 / STEP_SECONDS):]
            if r[-2] > recent.mean() + recent.std():
                hit = now - STEP_SECONDS
                # distance from the hit to the nearest beat (the last one or the next one)
                error = hit - (self.next_beat - self.period)
                if error > self.period / 2:
                    error -= self.period
                if abs(error) < 0.25 * self.period:
                    with self.lock:
                        self.next_beat += BEAT_NUDGE * error
        # 4. the flash itself happens in tick(), driven by the clock

    def _best_phase_for(self, period, now, band):
        """Line the beats up with the music: try every starting point and keep the one
        whose beats over the last ~4 s land on the most hits. Returns the next beat time."""
        r = np.where(self.snap_real, self.snap[band], 0.0)
        steps = period / STEP_SECONDS
        beats_back = max(2, int(4.0 / period))
        offsets = np.arange(int(np.ceil(steps)))                   # where the last beat was
        idx = (len(r) - 1 - offsets[:, None] - np.arange(beats_back)[None, :] * steps).round().astype(int)
        idx = np.clip(idx, 0, len(r) - 1)
        best = int(offsets[np.argmax(r[idx].sum(axis=1))])
        nxt = self.snap_time - best * STEP_SECONDS + period   # the history ends at the snapshot
        while nxt < now:
            nxt += period
        return nxt

    def _fit(self, period, band=None):
        """How well a beat length suits the music right now, leaning towards PREFERRED_BPM."""
        return self._recent_repeat(period, band) * np.exp(
            -0.5 * (np.log2(60.0 / period / PREFERRED_BPM) / 0.9) ** 2)

    def _snapshot(self):
        """Copy the history into arrays once per tempo check (cheaper than doing it each time),
        and prepare the last ~3 s of each range."""
        self.snap_real = np.array(self.real, dtype=bool)
        self.snap = [np.array(r) for r in self.rhythms]
        steps = int(3.0 / STEP_SECONDS)
        real = self.snap_real[-steps:]
        m = real.astype(float)
        self.recent = []
        for r in self.snap:
            r = r[-steps:]
            if real.sum() < 10 or r[real].std() < MIN_CHANGE:
                self.recent.append(None)   # too little going on in this range to be a beat
                continue
            e = _tame(r, real)
            self.recent.append((e, m, float(e @ e) / m.sum()))

    def _recent_repeat(self, period, band=None):
        """How strongly the last ~3 s repeat at this beat length (about 0-1)."""
        prepared = self.recent[self.use if band is None else band]
        if prepared is None:
            return 0.0
        e, m, per_step = prepared                            # per_step: energy of a real step
        k = period / STEP_SECONDS
        best = 0.0
        for lag in (int(np.floor(k)), int(np.ceil(k))):
            pairs = float(m[lag:] @ m[:-lag]) if 0 < lag < len(e) else 0.0
            if pairs >= 5 and per_step > 0:                  # compare only real steps
                best = max(best, float(e[lag:] @ e[:-lag]) / pairs / per_step)
        return best

    def _beat_clear_again(self, now):
        """The beat is clear (again). If it had been unclear, line the flashes back up with the
        music, since the beat clock ran on its own meanwhile."""
        if self.weak_since is not None:
            self.weak_since = None
            nxt = self._best_phase_for(self.period, now, self.use)
            with self.lock:
                self.next_beat = nxt

    def _analyse_band(self, band):
        """Best tempo for one pitch range over the last ~8 s: (score, period, repeat)."""
        real = self.snap_real
        e = _tame(self.snap[band], real)
        n = len(e)
        spectrum = np.fft.rfft(e, 2 * n)
        repeat = np.fft.irfft(spectrum * np.conj(spectrum))[:n]   # autocorrelation
        if self.snap_pairs is None:                                # same for every range
            ms = np.fft.rfft(real.astype(float), 2 * n)
            self.snap_pairs = np.fft.irfft(ms * np.conj(ms))[:n]   # real-step pairs per gap
        pairs = self.snap_pairs
        lo = max(1, int(60.0 / MAX_BPM / STEP_SECONDS))
        hi = min(n - 2, int(np.ceil(60.0 / MIN_BPM / STEP_SECONDS)))
        if repeat[0] <= 0 or hi <= lo + 1 or pairs[0] < 10:
            return 0.0, None, 0.0
        repeat = (repeat / np.maximum(pairs, 1.0)) / (repeat[0] / pairs[0])   # ignore placeholders
        cand = np.arange(lo, hi + 1)
        lean = np.exp(-0.5 * (np.log2(60.0 / (cand * STEP_SECONDS) / PREFERRED_BPM) / 0.9) ** 2)
        scores = repeat[cand] * lean
        k = int(cand[np.argmax(scores)])
        a, b, c = repeat[k - 1], repeat[k], repeat[k + 1]           # exact peak between steps
        bend = a - 2 * b + c
        period = (k + (0.5 * (a - c) / bend if bend != 0 else 0.0)) * STEP_SECONDS
        return float(scores.max()), period, float(repeat[k])

    def _tempo_stage(self, now):
        """One part of a tempo check. Step 0 copies the history; then one pitch range is
        analysed per step (only the followed one while flashing); the last step decides."""
        bands = len(self.rhythms)
        if self.stage == 0:
            self._snapshot()
            self.snap_pairs = None
            self.snap_time = now
            self.results = [None] * bands
        else:
            j = self.stage - 1
            if self.period is None or j == self.use:
                self.results[j] = self._analyse_band(j)
        self.stage += 1
        if self.stage > bands:
            self.stage = None
            self._update_tempo(now)

    def _update_tempo(self, now):
        """Work out the tempo from the last ~8 s, and decide from the last ~3 s whether
        there is a beat right now (start / keep / stop flashing)."""
        bands = range(len(self.rhythms))

        # Not flashing yet: follow the pitch range that repeats most clearly, and start once
        # both its last 8 s and last 3 s repeat clearly at its tempo, several checks in a row
        # (noise and talking repeat a little by chance, music much more).
        if self.period is None:
            # Just lost the beat in this song? If the old tempo fits the last 3 s again (twice
            # in a row), pick it straight back up instead of starting from scratch.
            if self.last_period and now - self.lost_at < REFIND_SECONDS:
                fits = [self._recent_repeat(self.last_period, j) for j in bands]
                j = int(np.argmax(fits))
                self.refind = self.refind + 1 if fits[j] >= MIN_RHYTHM else 0
                if self.refind >= 2:
                    nxt = self._best_phase_for(self.last_period, now, j)
                    with self.lock:
                        self.period, self.next_beat = self.last_period, nxt
                    self.use, self.bpm = j, 60.0 / self.last_period
                    self.locked_at = now - 10.0            # an established beat, picked back up
                    self.strong = self.pending = self.refind = 0
                    self.weak_since = None
                    return
            results = [r or (0.0, None, 0.0) for r in self.results]
            j = int(np.argmax([r[0] for r in results]))
            _, period, repeat = results[j]
            if period and repeat >= MIN_RHYTHM and self._recent_repeat(period, j) >= MIN_RHYTHM:
                self.strong += 1
            else:
                self.strong = 0
            if self.strong >= START_CHECKS:
                # pick between this tempo and double/half speed the same way later checks
                # judge it, so the lights don't switch speed a few seconds in
                options = [p for p in (period, period * 2, period / 2)
                           if MIN_BPM <= 60.0 / p <= MAX_BPM and p / STEP_SECONDS < len(self.real) - 5]
                period = max(options, key=lambda p: self._fit(p, j))
                nxt = self._best_phase_for(period, now, j)
                with self.lock:
                    self.period, self.next_beat = period, nxt
                self.use = j
                self.bpm = 60.0 / period
                self.locked_at, self.song_rms = now, self.rms_avg
                self.strong = self.pending = 0
                self.weak_since = None
            return

        # Flashing: if another pitch range now shows the current beat much more clearly (e.g.
        # people started talking over the middle range), follow that one instead.
        fits = [self._fit(self.period, j) for j in bands]
        best = int(np.argmax(fits))
        if (best != self.use and fits[best] > 1.3 * fits[self.use]
                and self._recent_repeat(self.period, best) >= MIN_RHYTHM):
            self.switch_votes = self.switch_votes + 1 if self.switch_to == best else 1
            self.switch_to = best
            if self.switch_votes >= 2:                     # clearly better twice in a row
                self.use, self.switch_votes = best, 0
        else:
            self.switch_votes = 0

        # The range being followed lost the beat: switch to another range that still clearly
        # has it, or else keep flashing at the current tempo for up to HOLD_SECONDS and then
        # stop (the song ended, or only background noise or talking is left).
        if self._recent_repeat(self.period) < STOP_RHYTHM:
            others = [j for j in bands if self._recent_repeat(self.period, j) >= MIN_RHYTHM]
            if others:
                self.use = max(others, key=lambda j: self._fit(self.period, j))
                self._beat_clear_again(now)
                return
            # A clearly different new tempo (the song changed speed, or a new song started)?
            new = self.results[self.use][1] if self.results[self.use] else None
            if new:
                ratio = new / self.period
                related = min(abs(ratio - r) / r for r in (1.0, 2.0, 0.5, 1.5, 2.0 / 3.0)) < 0.08
                if not related and self._recent_repeat(new) >= MIN_RHYTHM:
                    self.pending += 1
                    if self.pending >= 2:
                        nxt = self._best_phase_for(new, now, self.use)
                        with self.lock:
                            self.period, self.next_beat = new, nxt
                        self.bpm, self.pending, self.locked_at = 60.0 / new, 0, now
                        self.weak_since = None
                    return
            if self.weak_since is None:
                self.weak_since = now
            # How long to keep flashing at the old tempo: long for a well-established beat
            # while the music carries on; short for a beat only just found (maybe a false one)
            # or when the sound got much quieter (the song has ended).
            established = now - self.locked_at >= 6.0
            quieter = self.rms_avg < 0.3 * self.song_rms
            hold = HOLD_SECONDS if established and not quieter else 1.5
            if now - self.weak_since >= hold:              # unclear for too long: stop
                self.last_period, self.lost_at, self.refind = self.period, now, 0
                with self.lock:
                    self.period = self.next_beat = None
                self.bpm = 0.0
                self.strong = self.pending = 0
                self.weak_since = None
                for r in self.rhythms + [self.real]:        # forget the old song
                    keep = list(r)[-int(3.0 / STEP_SECONDS):]
                    r.clear()
                    r.extend(keep)
            return                         # meanwhile keep flashing at the current tempo
        self._beat_clear_again(now)

        if self.results[self.use] is None:
            return                         # the followed range changed during this check
        _, period, _ = self.results[self.use]
        if period is None:
            return
        if abs(period / self.period - 1) < 0.08:
            with self.lock:
                self.period = 0.7 * self.period + 0.3 * period   # small drift: follow smoothly
            self.bpm = 60.0 / self.period
            self.pending = 0
            return
        # Double, half, 1.5x or 2/3 speed: never switch. Songs often go "half-time", "double-time"
        # or into a triplet feel for a section while the beat underneath stays the same, so the
        # current count still lines up and the lights shouldn't suddenly change speed.
        ratio = period / self.period
        if min(abs(ratio - r) / r for r in (2.0, 0.5, 1.5, 2.0 / 3.0)) < 0.05:
            self.pending = 0
            return
        # Any other big change (a new song, a real tempo change): switch once the new tempo fits
        # the last few seconds clearly better (by 20%) three checks in a row.
        if self._fit(period) < 1.2 * self._fit(self.period):
            self.pending = 0
            return
        self.pending += 1
        if self.pending >= 3:
            nxt = self._best_phase_for(period, now, self.use)
            with self.lock:
                self.period, self.next_beat = period, nxt
            self.bpm = 60.0 / period
            self.pending = 0

    def _debug_line(self, is_beat):
        self.debug_count = getattr(self, "debug_count", 0) + 1
        if is_beat or self.debug_count % 8 == 0:
            state = f"following {BAND_NAMES[self.use]:6}" if self.period else "searching       "
            print(f"rms {self.rms:6.0f}  tempo {self.bpm:5.1f} BPM  {state} "
                  f"{getattr(self, 'status', '')}  {'BEAT' if is_beat else ''}")


class _quiet_stderr:
    """Temporarily send low-level error messages to /dev/null (start-up noise only)."""

    def __enter__(self):
        import os
        sys.stderr.flush()
        self.saved = os.dup(2)
        self.null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(self.null, 2)

    def __exit__(self, *exc):
        import os
        os.dup2(self.saved, 2)
        os.close(self.null)
        os.close(self.saved)
        return False


class Audio:
    """Listens to the mic. Patterns use .beats, .last_beat, .level and .active().

    The mic is read by a tiny callback that only stores the sound, so the mic buffer
    rarely overflows while the Pi is busy. A separate thread analyses it; if that thread
    falls behind, it catches up without analysing the waiting sound, so nothing is lost."""

    def __init__(self):
        import pyaudio, queue
        self.pyaudio = pyaudio
        self.chunks = queue.Queue()
        self.Empty = queue.Empty
        with _quiet_stderr():     # hide ALSA/JACK messages about devices the Pi doesn't have
            self.pa = pyaudio.PyAudio()
        self.lost = 0
        self.skipped = 0
        self.restarts = 0
        self.work_ms = 0.0
        self.detector = None
        self.stream = self._open()
        if self.stream:
            threading.Thread(target=self._run, daemon=True).start()

    @property
    def beats(self):
        if not self.detector:
            return 0
        self.detector.tick(time.time())    # flash exactly when the beat clock says
        return self.detector.beats

    @property
    def last_beat(self):
        return self.detector.last_beat if self.detector else 0.0

    @property
    def level(self):
        return self.detector.level if self.detector else 0.0

    @property
    def period(self):
        """Seconds per beat while a beat is being followed, else None."""
        return self.detector.period if self.detector else None

    def active(self):
        """True while music with beats is playing."""
        return time.time() - self.last_beat < IDLE_SECONDS

    def _find_mic(self):
        for i in range(self.pa.get_device_count()):
            info = self.pa.get_device_info_by_index(i)
            if info["maxInputChannels"] > 0 and "usb" in info["name"].lower():
                return i, info["name"]
        return None, "default input"

    def _open(self):
        self.device, self.name = self._find_mic()
        for rate in SAMPLE_RATES:
            detector = Detector(rate)
            stream = self._start_stream(rate, detector.hop)
            if stream:
                self.detector = detector
                print(f"Listening on {self.name} at {rate} Hz")
                return stream
        print("No microphone found - running without music")
        return None

    def _callback(self, data, frames, time_info, status):
        # runs in the audio system's own thread: just store the sound, one step at a time
        now = time.time()
        step = len(data) // BUFFER_STEPS
        for k in range(BUFFER_STEPS):
            ended = now - (BUFFER_STEPS - 1 - k) * STEP_SECONDS    # when this part was heard
            self.chunks.put((data[k * step:(k + 1) * step], status if k == 0 else 0, ended))
        return (None, self.pyaudio.paContinue)

    def _start_stream(self, rate, hop):
        try:
            return self.pa.open(format=self.pyaudio.paInt16, channels=1, rate=rate,
                                input=True, input_device_index=self.device,
                                frames_per_buffer=hop * BUFFER_STEPS, stream_callback=self._callback)
        except Exception:
            return None

    def _restart(self):
        """The mic stopped sending sound: close it and open a fresh one."""
        try:
            self.stream.close()
        except Exception:
            pass
        while True:
            time.sleep(0.5)
            stream = self._start_stream(self.detector.rate, self.detector.hop)
            if stream:
                self.stream = stream
                self.restarts += 1
                if DEBUG:
                    print("mic: reopened")
                return

    def _run(self):
        d = self.detector
        while True:
            try:
                data, status, ended = self.chunks.get(timeout=1.0)
            except self.Empty:                 # no sound for a second: the mic stopped
                self.lost += 1
                d.reset()
                self._restart()
                continue
            if status & self.pyaudio.paInputOverflow:   # the mic itself dropped sound
                self.lost += 1
                d.glitch()
                if DEBUG:
                    print("mic: overflow, some sound was lost")
            # Behind (more than one delivery waiting)? Add the waiting sound without
            # analysing it (cheap), then analyse a newer step. Nothing is thrown away.
            while self.chunks.qsize() >= BUFFER_STEPS:
                d.catch_up(np.frombuffer(data, dtype=np.int16), ended)
                self.skipped += 1
                data, status, ended = self.chunks.get_nowait()
                if status & self.pyaudio.paInputOverflow:
                    self.lost += 1
                    d.glitch()
            started = time.time()
            d.status = (f"| work {self.work_ms:3.0f} ms, skipped {self.skipped}, "
                        f"lost {self.lost}, restarts {self.restarts}")
            d.process(np.frombuffer(data, dtype=np.int16), now=ended)
            self.work_ms = 1000.0 * (time.time() - started)

    def close(self):
        if self.stream:
            try:
                self.stream.stop_stream()
                self.stream.close()
            except Exception:
                pass
        self.pa.terminate()


def analyse_file(path):
    """Run the beat tracker over a 16-bit WAV file and print the beats it finds."""
    import wave
    with wave.open(path) as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        sys.exit("Please use a 16-bit WAV (arecord -f S16_LE makes one)")
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    d = Detector(rate)
    found, started = [], time.time()
    for i in range(0, len(samples) - d.hop + 1, d.hop):
        if d.process(samples[i:i + d.hop], now=(i + d.hop) / rate):
            found.append((i + d.hop) / rate)
    steps = max(1, len(samples) // d.hop)
    seconds = len(samples) / rate
    for t in found:
        print(f"{t:7.2f} s")
    print(f"tempo found: {d.bpm:.1f} BPM ({d.bpm / 60:.2f} beats per second)")
    clipped = int(np.sum(np.abs(samples) >= 32700))
    print(f"\n{len(found)} beats in {seconds:.1f} s ({60 * len(found) / seconds:.0f} per minute), {rate} Hz.")
    print(f"Loudness {np.std(samples):.0f} rms, {clipped} clipped samples"
          f"{' - lower the mic gain' if clipped > seconds * 10 else ''}. "
          f"Analysis took {1000 * (time.time() - started) / steps:.1f} ms per step (budget 32 ms).")


if __name__ == "__main__":
    files = [a for a in sys.argv[1:] if a.lower().endswith(".wav")]
    if not files:
        sys.exit(__doc__)
    for f in files:
        analyse_file(f)
