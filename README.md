# PixelCam

PixelCam is a chest camera for Pixel and a private photo journal. The first bench slice saves real JPEGs from a Freenove ESP32-S3 camera board to microSD.

## Camera bench

On Mac with Homebrew, install Arduino CLI, then build with the pinned Espressif core.

```sh
brew install arduino-cli
./tools/arduino install
./tools/arduino build
```

See [hardware setup](docs/HARDWARE.md) before connecting and uploading. Once the upload is approved, use the verified Freenove serial port.

```sh
./tools/arduino upload "$port"
./tools/arduino monitor "$port"
```

Send `?` for status, `c` for one picture, `b` for a three-picture burst, and `u` to unmount. A saved image appears under `/pixelcam` on the card. After `u` confirms unmount, disconnect the board before moving the card to the Mac reader. Open the JPEG in Preview and confirm its dimensions with `sips -g pixelWidth -g pixelHeight /path/to/img000001.jpg`. Keep real photos in ignored `data/`.

[Alpha specification](docs/ALPHA_SPEC.md) · [Test status](docs/STATUS.md)

## Synthetic ingest client

Once the local ingest API is running, set `PIXELCAM_DEVICE_TOKEN` to its test device token in the environment. The client generates three JPEGs, retries an upload, tests incomplete finalization, and completes the session twice.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install Pillow==13.0.0
.venv/bin/python tools/simulate_session.py --base-url http://127.0.0.1:8000
```
