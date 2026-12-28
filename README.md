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

## Offline session bench controls

Send `s` to start a session. Use `c` or `b` during the session and send `e` to explicitly end it. Then send `u` before disconnecting the board and moving the card to the Mac.

Each session is stored under `/pixelcam/sessions/<session-id>/`. The `photos/` folder contains JPEGs and JSON metadata with the same photo ID as the filename. A burst shares one event ID, and each frame has its own photo ID. Manual captures have relative offsets and null wall-clock and heart-rate fields.

On explicit end, `manifest.json` records the duration, status, expected photo IDs and count. On reboot, any session directory without a final manifest is marked interrupted and its files are preserved for inspection. A session with a capture or storage fault also ends as interrupted. The unmount command requires the active session to be ended first.

[Alpha specification](docs/ALPHA_SPEC.md) · [Test status](docs/STATUS.md)

## Local gallery

Install Django and run the local setup commands. The gallery listens on the Mac's loopback address. SQLite, the Django key and photos are stored in ignored `data/`.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r server/requirements.txt
./tools/gallery migrate
./tools/gallery createsuperuser
./tools/gallery import_session "/Volumes/NO NAME/pixelcam/sessions/<session-id>" --title "Saturday evening walk"
./tools/gallery serve
```

Open [PixelCam on this Mac](http://127.0.0.1:8000/) and sign in. Imports are drafts and are visible to staff. Staff can optionally set a title on import or use **Rename album** on the album page. Reimporting keeps the existing album and its title. Non-staff users can see published albums after sign-in. Originals and downloads always require authorization. The admin can publish a draft from its album record.

Run the gallery tests with `./tools/gallery test gallery`.

## Synthetic ingest client

The device API is planned. When it is available, set `PIXELCAM_DEVICE_TOKEN` to its test device token in the environment. The client generates three JPEGs, retries an upload, tests incomplete finalization, and completes the session twice.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install Pillow==13.0.0
.venv/bin/python tools/simulate_session.py --base-url http://127.0.0.1:8000
```
