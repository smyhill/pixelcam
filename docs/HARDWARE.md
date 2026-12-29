# Hardware

Target is the Freenove FNK0085 red ESP32-S3 WROOM N16R8 camera board. The bench board reports ESP32-S3 revision v0.2, 16 MiB quad flash, 8 MiB OPI PSRAM and a GalaxyCore GC0308 camera (PID `0x009b`). The first capture used a detected 30,302,797,824-byte microSD card.

| Interface | GPIO |
| --- | --- |
| Camera SCCB data / clock | 4 / 5 |
| Camera VSYNC / HREF / XCLK / PCLK | 6 / 7 / 15 / 13 |
| Camera D0 through D7 | 11, 9, 8, 10, 12, 18, 17, 16 |
| Camera PWDN / RESET | Neither assigned by the Freenove profile |
| SD_MMC 1-bit CMD / CLK / D0 | 38 / 39 / 40 |
| Onboard BOOT button | 0, active low, used after startup |
| Onboard RGB LED | 48 |

The bench uses a 10 MHz XCLK and an OPI PSRAM framebuffer. It tries SVGA JPEG first. On the GC0308, the driver reports that JPEG is unsupported, so the sketch retries in VGA RGB565 and encodes the frame to JPEG in firmware. The ESP32-S3 profile uses QIO flash, a 16 MB partition table and UART serial over the USB bridge. The sketch does not format the card on mount failure.

With USB power disconnected, check the camera connection and insert the included FAT32 card. Connect the board's USB-to-UART programming port with a data-capable USB cable. Compare `ls /dev/cu.*` before and after. Confirm the port and chip before the first upload. Disconnect power before reseating the camera or card. Use the board on a clean, nonconductive bench surface. Any later USB power bank test is bench-only. Wearable power and mounting remain open gates under the alpha spec.

[Freenove board and USB guide](https://docs.freenove.com/projects/fnk0085/en/latest/fnk0085/codes/C/Preface.html) · [Freenove camera and SD reference](https://github.com/Freenove/Freenove_ESP32_S3_WROOM_Board/tree/main/C/Sketches/Sketch_07.3_Camera_SDcard)

## USB power bank bench test

Use a charged USB power bank on the bench. Power the Freenove through its USB programming connector with a normal 5 V USB supply from the bank. Leave the other USB port disconnected. Aim at a non-private subject and keep the bare board on a clean, nonconductive surface.

With the card on the Mac, make sure previous `power-bank.running` and `power-bank.done` files have been archived before creating a new empty `pixelcam/power-bank.arm` file on the card. Eject the card, put it in the unpowered board, and connect the power bank. The firmware consumes the marker on boot, takes a photo, leaves the RGB LED off through a 10-second smoke-test interval, and takes a second photo. It logs both filenames and their completion times in milliseconds since boot.

Green means the firmware completed the test and unmounted the card. Red indicates failure. If the RGB LED never shows a completion color, allow 30 seconds from power-on before disconnecting and checking the card. Always disconnect the bank before removing the card. A `power-bank.done` log with two decodable images and at least 10,000 ms between checkpoints confirms the board stayed operational through the smoke test. A `.running` log indicates the test began and finalization did not complete. The earlier five-minute run is recorded in STATUS.md.

## Private test walk

Use the current firmware and a provisioned gallery to make a short test without notifying anyone. Over USB serial, send `x` to start a private test walk, `c` to take one photo, then `e` to end. You can also send simulated heart-rate samples during the test. The card keeps the session, and the Freenove automatically tries to sync it over the configured Wi-Fi.

The Freenove waits for the server to acknowledge private test mode before uploading files. The result appears as **Private test** in the owner's gallery and in **Sync status**. Test walks stay private and queue no email or text. Sync status shows the retry details after the Freenove reaches the server again.
