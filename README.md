# Christmas Lights (Raspberry Pi)

Addressable Christmas tree lights driven from a Raspberry Pi, with patterns that
can follow the beat of music picked up by a USB microphone (or run on their own timers).

## Layout

| Path | Purpose |
| --- | --- |
| `tree_music.py` | Main program: runs the light patterns, synced to music by default |
| `tree_audio.py` | Microphone listener + tempo/beat detector used by `tree_music.py` |
| `tree-lights.service` | systemd unit template for running `tree_music.py` at boot |
| `install-service.sh` | Generates and installs `tree-lights.service` for this checkout's path |
| `update.sh` | Pulls `origin/main`, updates dependencies, and restarts the lights |
| `tree-lights-update.service`, `tree-lights-update.timer` | systemd units for polling GitHub |
| `install-updater.sh` | Installs the auto-update timer and sudoers rule |
| `sample_scripts/` | Small standalone experiments (LED tests, pattern prototypes) |
| `audio_samples/` | WAV recordings for testing beat detection without hardware |
| `requirements.txt` | Python dependencies |

The `.venv/` directory on the Pi is the Python virtual environment and is **not**
tracked in git.

## Hardware

- Raspberry Pi with a WS2811/WS2812 LED strip (default: 148 LEDs on GPIO 18)
- USB microphone for music sync

Pin, LED count, brightness and other settings are constants at the top of
`tree_music.py` and `tree_audio.py`.

## Setup on the Pi

Install the system packages first (Raspberry Pi OS):

```bash
sudo apt update
sudo apt install -y git python3-venv libopenblas0 libportaudio2
```

Then clone the repo and create the virtual environment:

```bash
git clone https://github.com/sunnyone91/christmas-lights-rpi.git
cd christmas-lights-rpi
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Packages installed (see `requirements.txt`):

- `numpy` — audio analysis in `tree_audio.py` (needs `libopenblas0`)
- `pyaudio` — microphone input (needs `libportaudio2`)
- `rpi_ws281x==5.0.0` — LED strip driver (Linux/Raspberry Pi only; skipped on macOS/Windows by a platform marker in `requirements.txt`)

## Running

```bash
# Normal: patterns follow the music
sudo .venv/bin/python tree_music.py

# Print tempo, loudness and beats for debugging
sudo .venv/bin/python tree_music.py --debug

# Ignore the mic; patterns run on their own timers
sudo .venv/bin/python tree_music.py --no-music
```

Test beat detection on a recording (no LEDs needed):

```bash
python3 tree_audio.py audio_samples/test44.wav
```

## Run at boot (systemd)

`tree-lights.service` is a template: the `@REPO_DIR@` placeholder is filled in
with this checkout's path, so the repo can live anywhere. Install it with:

```bash
sudo ./install-service.sh
```

The script writes the unit to `/etc/systemd/system/`, reloads systemd, and
enables and restarts the service. Re-run it if you move the repo. Use
`./install-service.sh --render` to preview the generated unit without installing.

## Automatic updates

`update.sh` runs `git fetch origin main` and, if there are new commits,
fast-forwards the checkout, reinstalls `requirements.txt` if it changed, and
either restarts `tree-lights.service` or re-runs `install-service.sh` if the
unit file changed.

Install the updater (run once on the Pi):

```bash
sudo ./install-updater.sh
```

This installs:

- `christmas-lights-update.service` and `christmas-lights-update.timer` in
  `/etc/systemd/system/` — polls GitHub every 2 minutes
- `/etc/sudoers.d/christmas-lights-update` — lets the updater restart
  `tree-lights.service` (or re-run `install-service.sh`) without a password

Useful commands:

```bash
systemctl list-timers christmas-lights-update.timer
journalctl -u christmas-lights-update.service -n 20 --no-pager
./update.sh                          # check/apply an update right now
./install-updater.sh --render        # preview generated unit/sudoers files
```

Note: `update.sh` only fast-forwards, so avoid editing tracked files directly on
the Pi. Re-run `sudo ./install-updater.sh` if the update timer/unit templates
change.
