# PixelCam status

## December 27, 2026

- Verified local Apple silicon Mac running macOS 15.7.3 (24G419). Git 2.39.5, GitHub CLI 2.87.3, Codex CLI 0.180.0, Arduino CLI 1.6.1 and Python 3.12.16. Python imports SSL and runs an isolated virtual environment.
- Authenticated GitHub as `smyhill`. Created and verified private [smyhill/pixelcam](https://github.com/smyhill/pixelcam). Local checkout is `~/Projects/pixelcam` on `main`.
- Built the Freenove N16R8 bench profile with Arduino-ESP32 3.3.13 and esptool 5.3.1. The final build completed without warnings and reported 445,005 bytes of flash and 34,444 bytes of global memory.
- Verified the synthetic ingest client over loopback HTTP with a test stub. All three JPEGs decoded at 800×600, SHA-256 metadata matched, IDs remained stable on retry, and the sequence included incomplete and repeated completion. Django API and gallery integration remain pending.
- No Freenove USB or serial interface detected. Physical flash and PSRAM capacity, board revision, camera ID, microSD capture, JPEG inspection, burst timing and USB power-bank testing remain pending.

### Next bench action

With the board unplugged, seat the camera and included microSD, then connect the USB-to-UART programming port with the USB-C data cable. Compare the USB inventory and serial ports, identify the chip, and obtain first-upload approval before writing firmware. Keep the board off Pixel for bench tests.

```sh
cd ~/Projects/pixelcam
ls /dev/cu.*
./tools/arduino install
./tools/arduino build
./tools/arduino upload "$port"
./tools/arduino monitor "$port"
```

Send `c` for the first picture and `b` for the burst. Record serial output for camera ID, file sizes and timing. Send `u` before disconnecting the board and moving the card to the Mac reader. Decode and visually inspect the image locally.
