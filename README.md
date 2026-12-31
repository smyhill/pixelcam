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
pixelcam_owner_id="$(./tools/gallery shell --verbosity 0 -c 'from django.contrib.auth import get_user_model; print(get_user_model().objects.get(username="YOUR_USERNAME").pk)')" && printf '%s\n' "$pixelcam_owner_id" > data/.owner-user-id
./tools/gallery import_session "/Volumes/NO NAME/pixelcam/sessions/<session-id>" --title "Saturday evening walk"
./tools/gallery serve
```

Replace `YOUR_USERNAME` with the superuser you created. That account alone can use Django admin, publish albums, and return them to draft. For a hosted deployment, set `PIXELCAM_OWNER_USER_ID` to that account’s ID in the hosted database.

Open [PixelCam on this Mac](http://127.0.0.1:8000/) and sign in. Imports are drafts and are visible to staff. On the album page, staff can rename the album, mark favorite photos, and choose its cover. The owner can **Hide photo** or **Restore photo** while reviewing a draft. Hiding the cover lets the gallery use the first visible photo instead. **Publish album** shares the album and its visible photos with signed-in viewers. The owner can separately allow the heart-rate chart and photo heart-rate details, and enable the CSV download. Both options start off for new drafts. Return the album to draft to revise the sharing choices and publish it again. Reimporting keeps the existing album and its edits.

On the homepage, switch from **Albums** to **Photos** to see a thumbnail grid across accessible albums. The grid starts with the most recently imported albums and shows up to 72 photos per page.

In **Albums**, the owner sees **Ready to Review** with the newest drafts first and counts for visible and hidden photos. Tap the draft title to open the album or tap its photo to open that frame in the swipe viewer. Publishing moves the album out of the queue. Expand **Private test walks** below the queue to inspect completed tests, newest first. Only the owner can see them, and they cannot be published.

Any signed-in viewer can use **Share album** on a published album. The link opens the album after the recipient signs in. Album dates use the recorded walk start or earliest available photo timestamp. Albums without a recorded capture time show their import date.

Album photos from the same capture burst appear together. Tap a photo to view it full-screen. Swipe, use **Previous** and **Next**, or press the arrow keys to browse that page or the current album filter. Tap **Info** to toggle the photo's album, time, image size, and available capture details. Use **Download** to save the current original. During draft review in Photos or an album, the owner can favorite, hide, restore, or set the current visible photo as the cover from the viewer.

Run the gallery tests with `./tools/gallery test gallery`.

### Pixel Post and viewer invites

Open **Preview Pixel Post** as staff to see the email and text message. The downloadable `.eml` includes an inline cover JPEG when available. Text messages include a link that requires sign-in. Email is in preview mode.

Publishing an album with photos queues one job per active viewer and selected channel. The owner can see results under **Preview Pixel Post** and use **Process outbox** to run previews. Returning an album to draft or changing delivery preferences cancels pending work. On a hosted site with Textbelt enabled, the worker sends texts only to opted-in, verified numbers.

When device sync or a microSD import first makes an album with photos ready, Pixel Post queues one owner review text. Its link opens the private draft after owner sign-in. Publishing cancels a pending review text. See [hosted SMS setup](docs/HOSTING.md#enable-pixel-post-texts) to activate delivery.

Start the worker with `./tools/gallery run_pixel_post_worker`. Use `--once` to process jobs that are currently due and exit. The worker uses `PUBLIC_BASE_URL` for album links and defaults to `http://127.0.0.1:8000`.

Any signed-in account can open **Menu → Invite a viewer** to create and share a one-use link that expires after seven days. Invitees request a viewer account and choose email, text, both, or neither. The owner reviews each signup under **Menu → Viewer requests**. Approved viewers can sign in to see published albums and update their choices under **Delivery preferences**. Use the hosted gallery to invite viewers from other devices.

The owner can open **Menu → Manage viewers** to revoke an active viewer's access or cancel an unused invite. Revocation ends the viewer's sessions and cancels pending Pixel Post notifications.

## Hosted gallery

See the [Render setup](docs/HOSTING.md) for deployment, the owner account, and the `pixelcam.myhill.net` DNS record.

## Local device sync

The gallery stays on loopback. A separate HTTPS listener serves the device API on the Mac's LAN address. Use the same 2.4 GHz compatible network for the Freenove and the Mac. The Freenove joins Wi-Fi only when asked to sync and verifies the development server certificate and hostname. Never copy the server's private key to the board.

```sh
umask 077
mkdir -p data/device-tls
lan_ip="$(ipconfig getifaddr en0)"
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -sha256 \
  -subj '/CN=PixelCam Local Device API' \
  -addext "subjectAltName=IP:$lan_ip,DNS:$lan_ip" -addext 'extendedKeyUsage=serverAuth' \
  -keyout data/device-tls/server.key -out data/device-tls/server.crt
printf 'https://%s:8443\n' "$lan_ip" > data/device-tls/origin
./tools/gallery migrate
./tools/gallery provision_device Freenove freenove-device.token
./tools/gallery serve_device --host "$lan_ip" --port 8443 \
  --cert data/device-tls/server.crt --key data/device-tls/server.key
```

Run `.venv/bin/python tools/configure-sync` in Terminal to supply Wi-Fi credentials locally, then build and flash. The generated firmware header and the credentials under `data/` are ignored by Git. If the Mac's IP changes, update the certificate and origin, then rebuild the device configuration.

Start a Polar walk with `r` and end it with `e`. The Freenove records to microSD with Wi-Fi off. Ending the walk queues the completed session. While idle, the board periodically tries the configured home network and uploads queued walks when it joins. Keep the board powered, or power it back on at home to resume its queue. The gallery shows a draft only after the API verifies the entire manifest, including any telemetry. The originals and the upload receipt stay on microSD.

For bench work, `s` starts a card-only session and `a` starts a simulated walk that will auto-sync after `e`. Older sessions and card-only bench sessions can still be sent with `y <session-id>`.

### Start and end from the board

With the Freenove already powered, hold its **BOOT** button for about a second and release. The RGB LED turns blue when the walk starts. Hold and release again to end the walk. Amber means the completed session is queued, green means the local gallery acknowledged it, and red means the board hit a fault. Release BOOT before powering on because GPIO0 selects the ESP32-S3 boot mode.

For a one-shot simulated walk, send `z` over serial before switching to the USB power bank. Start with BOOT, then wait for the RGB LED to turn purple once the simulated trace and burst finish. Use BOOT again to end and queue the session. After the one-shot test, BOOT uses the configured Polar sensor for future walks.

If Wi-Fi drops during sync, the board rejoins and retries the affected request using the same IDs and file digests. Each request has up to four attempts with increasing backoff. A queued walk stays pending on microSD if those attempts run out. The board checks again on its own and resumes pending walks after reboot. The bench replay accepts `--sync --drop-test` to test temporary drops on the Freenove alone and `--auto-sync` to check automatic upload.

Open **Sync status** as the owner to see each device's last check-in and recent uploads. An incomplete upload shows **Uploading** while it has recent activity, and **Waiting to resume** after five minutes without activity. **Complete** links to the verified album. Offline walks appear after the device starts sending them, and an idle board with no uploads does not send check-ins.

To run the synthetic HTTPS smoke test, create a separate simulator device and pass the trusted certificate to the client.

```sh
./tools/gallery provision_device Simulator simulator-device.token
PIXELCAM_DEVICE_TOKEN="$(cat data/simulator-device.token)" \
  .venv/bin/python tools/simulate_session.py --base-url "$(cat data/device-tls/origin)" \
  --ca-file data/device-tls/server.crt
```

## Polar H10 logger

Install the Mac BLE dependency and run the nine-second simulation.

```sh
.venv/bin/python -m pip install -r tools/requirements-heart-rate.txt
.venv/bin/python tools/log_heart_rate.py --simulate --note "H10 smoke test"
```

When the strap arrives, the first hardware check is a short seated test on a person. Follow Polar's fitting instructions. Scan for the active strap and pass its ID explicitly. On macOS the ID is a CoreBluetooth UUID for this Mac. If prompted, allow Bluetooth for the Terminal or app running the logger in **System Settings → Privacy & Security → Bluetooth**.

```sh
.venv/bin/python tools/log_heart_rate.py --scan
.venv/bin/python tools/log_heart_rate.py --device "<id from scan>" --duration 15 --note "Seated"
.venv/bin/python -m unittest discover -s tools -p test_log_heart_rate.py
```

CSV files default to ignored `data/heart-rate/`. Logs distinguish simulated and live sources, include UTC and monotonic timestamps, and record contact status, RR intervals, disconnects, and optional activity notes. The one-second snapshots count a sample as fresh for up to three seconds while connected if BPM is nonzero and contact has not been reported lost. This is a logger coverage check. RSSI appears only on the initial advertisement row when available. The first strap test and the longer supervised Pixel feasibility test are separate checkpoints.

[Bleak macOS backend](https://bleak.readthedocs.io/en/latest/backends/macos.html) · [Bluetooth Heart Rate Service](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/HRS_v1.0/out/en/index-en.html)

### Simulated photo trigger on the Freenove

With the sync firmware flashed and the microSD in the Freenove, use a CSV from the H10 simulator to drive the detector over USB serial.

```sh
.venv/bin/python tools/replay_heart_rate.py data/heart-rate/<simulated-csv> \
  --port "<Freenove serial port>" --telemetry-output data/heart-rate/<card-copy.csv>
```

The replay repeats valid readings to warm up the rolling baseline, injects a rise with lost contact, then holds the rise with contact. It advances simulated time without waiting between sensor samples. The detector uses its regular timing thresholds and the camera runs a real three-frame burst. The optional `--sync` sends that session to the local HTTPS API, which labels the draft **Simulated heart-rate test**. Recorded BPM fields remain empty and simulated rates are stored separately. The original photos stay on microSD.

The board appends heart-rate rows to `/pixelcam/sessions/<session-id>/heart-rate.csv` on microSD. The CSV records the board's elapsed time, sample source, BPM, contact, usability and whether a sample triggered a burst. Replay rows carry a separate simulated clock and simulated BPM. Live sessions record notification age and periodic gaps during missing or unusable readings. A completed manifest lists the CSV and row count. An interrupted session retains its readable rows, with the final count left unknown.

Send `t <session-id>` while idle to read the CSV back over USB. The replay's `--telemetry-output` option verifies a completed trace and saves a local copy. Use `--auto-sync` to exercise the automatic upload path. On the album page, tap a linked chart marker or use **View burst photos** to jump to the first available photo in that burst. Simulated sessions use their virtual clock for the chart and label it separately from photo capture offsets. Synced CSVs are private files under ignored `data/telemetry/`.

### Compare heart-rate sensitivity on the Mac

Run the offline report with the Mac's C++ command-line tools installed. It compiles the Freenove detector locally, then compares the current firmware with more and less sensitive thresholds on the same input. The report shows predicted burst times, each trigger's smoothed heart rate and baseline, and any bursts recorded in the Freenove CSV. It uses the elapsed times available in the recording.

```sh
.venv/bin/python tools/heart_rate_report.py --demo --output data/heart-rate/demo-report.html
.venv/bin/python tools/heart_rate_report.py data/heart-rate/walk.csv --output data/heart-rate/walk-report.html
```

A Freenove telemetry download or a Mac logger CSV works as input. To compare your own thresholds, add `--profile "Moderate rise" 12 25` for a rise of at least 12 BPM and 25 percent. Keep reports from actual walks private alongside their CSVs. Replay never changes the board's settings.

### Direct Polar H10 connection

When the sensor arrives, use its printed sensor ID with the Freenove serial monitor. The Mac's Bluetooth UUID is specific to the Mac. Send `p <sensor-id>` to save the ID on the board and `r` to start an H10 session. The Freenove looks for the matching Polar H10 name and subscribes to the standard Heart Rate Measurement characteristic. Only that configured target is retried on disconnect. Use `e` to end. The board stops the Polar receiver before it attempts automatic sync. Send `p -` while idle to clear the saved ID.

For the first hardware check, wet the strap electrodes, snap on the sensor, and wear it while seated. Follow Polar's Flow pairing instructions for first use. Close Flow and disconnect any watch from the strap during the board test so the Freenove can connect directly. Keep Secure mode on.

With the updated sketch flashed, the camera and microSD installed, and the Freenove on USB, run:

```sh
.venv/bin/python tools/check_polar_h10.py --port /dev/cu.YOUR_FREENOVE_PORT --sensor-id YOUR_POLAR_ID
```

This uses `v` for a 20-second card-only check, then reads the CSV back from the microSD over USB. It confirms a subscription and at least five usable live samples, with photos and auto-sync disabled for the check. The CSV stays in ignored `data/heart-rate/`. The normal `r` walk still uses the detector and automatic sync.

[Polar H10 pairing instructions](https://support.polar.com/e_manuals/h10-heart-rate-sensor/polar-h10-user-manual-english/pairing.htm) · [NimBLE-Arduino](https://github.com/h2zero/NimBLE-Arduino)

## Smart picks and Pixel’s Highlights

Open a draft as the owner and browse **All photos**. Smart picks compare visible frames in each burst for detail and exposure. Similarity compares small color maps within the burst. Warnings can also appear on intentionally soft or low-light photos. No recommendations change the album. Star the shots you want to keep as favorites.

**Highlights** shows signed-in viewers the visible favorites from published albums, newest imports first. Tap a photo to swipe, or its walk title to open the original album. Play a looping slideshow with two or more favorites, or download the collection as a ZIP. Returning an album to draft removes its photos from Highlights.

## Camera health

Open **Menu → Sync status & camera health** as the owner. Last check-in means an authenticated device contacted the server. Last successful sync means a completed upload with a known completion time. Unfinished uploads count registered walks still missing completion, including private tests. Walks stored only on the card cannot appear here.

At session registration, compatible firmware sends an optional `health` object with `sd_total_bytes`, `sd_free_bytes` and, when available, `wifi_dbm`. These are snapshots of the mounted filesystem and signal at registration. The dashboard flags less than 256 MiB free. The external USB power bank has no battery-level data connection to the camera.

Older firmware can continue syncing. Until the first compatible registration, card space and signal read **Not reported**. Resuming a transfer may skip registration, so check the measurement time. The registration version stays `bench-sync-v1` to preserve retries of interrupted walks.
