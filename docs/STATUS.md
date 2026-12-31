# PixelCam status

## December 27, 2026

- Verified local Apple silicon Mac running macOS 15.7.3 (24G419). Git 2.39.5, GitHub CLI 2.87.3, Codex CLI 0.180.0, Arduino CLI 1.6.1 and Python 3.12.16. Python imports SSL and runs an isolated virtual environment.
- Authenticated GitHub as `smyhill`. Created and verified private [smyhill/pixelcam](https://github.com/smyhill/pixelcam). Local checkout is `~/Projects/pixelcam` on `main`.
- Built the Freenove N16R8 bench profile with Arduino-ESP32 3.3.13 and esptool 5.3.1. The final build completed without warnings and reported 445,005 bytes of flash and 34,444 bytes of global memory.
- Verified the synthetic ingest client over loopback HTTP with a test stub. All three JPEGs decoded at 800×600, SHA-256 metadata matched, IDs remained stable on retry, and the sequence included incomplete and repeated completion. Django API and gallery integration remain pending.
- Simon installed the camera and microSD and connected the board. macOS enumerated the USB serial bridge at `/dev/cu.usbmodem5C930709901`. Esptool's read-only `flash-id` identified an ESP32-S3 v0.2 with 8 MB embedded PSRAM and 16 MB quad flash, consistent with the N16R8 build profile.
- Pushed and verified initial commit `4c0a4cb` on private `origin/main` with Simon's approval.
- Flashed and verified firmware over the identified serial port. The first boot rejected sensor-native JPEG. Added the vendor RGB565 fallback with on-board JPEG encoding, then rebuilt and reflashed successfully.
- Confirmed a GC0308 sensor (PID `0x009b`). A serial `c` command saved `/pixelcam/img000001.jpg` at 640×480 and 34,282 bytes. Logged 323 ms frame acquisition, 277 ms JPEG encoding and 29 ms SD write. The firmware acknowledged `u` and unmounted the card.
- First-photo milestone passed. On the Mac's USB reader, the 30.3 GB FAT32 card mounted as `/Volumes/NO NAME`. The file size matched the serial log, `sips` identified a 640×480 JPEG, and Pillow fully decoded the RGB image. Opened the original in Preview and visually confirmed an indoor scene with a warm color cast.
- Pushed and verified the tested GC0308 firmware in commit `888f641` on private `origin/main`.
- Simon subsequently authorized making [smyhill/pixelcam](https://github.com/smyhill/pixelcam) public. GitHub reports public visibility.
- The serial `b` command saved a three-frame 640×480 burst and the board unmounted the card on `u`. Frame completions were 700 ms apart against a 500 ms target. Free PSRAM was 7,742,596 bytes at each frame. On the Mac, the three files decoded fully from the external FAT32 card, matched the sizes reported over serial, and had distinct decoded pixels.

| File | Bytes | Acquisition (ms) | JPEG encoding (ms) | SD write (ms) |
| --- | ---: | ---: | ---: | ---: |
| `img000002.jpg` | 32,218 | 320 | 275 | 29 |
| `img000003.jpg` | 34,193 | 388 | 276 | 30 |
| `img000004.jpg` | 34,634 | 387 | 277 | 30 |

- Built and flashed the marker-triggered USB power-bank bench test. The test firmware used 480,534 bytes of flash and 42,984 bytes of global memory. Mac USB flashing succeeded with flash verification. The FAT32 card was armed and ejected for the bank-only run.
- The USB power-bank bench test passed. Simon powered the board from the bank alone and observed a later green completion light. The Mac read `power-bank.done` and decoded both 640×480 JPEGs directly from the microSD. The board logged `img000005.jpg` (32,923 bytes) at 2,036 ms and `img000006.jpg` (53,477 bytes) at 302,553 ms. The measured gap was 300.517 seconds in the same boot, with no auto-shutdown during that interval. Temperature, current draw and full battery runtime remain unmeasured.

## Offline sessions

- Pushed and verified bench commits `867dab7` and `6ec0e91` on public `origin/main`.
- Added serial `s` and `e` controls, session-scoped photos and metadata, and a finalized manifest. The default USB power-bank smoke-test interval is now 10 seconds.
- Built without warnings with Arduino-ESP32 3.3.13 and flashed the Freenove. With the card absent, the firmware reported a mount failure. With the card installed, it rejected duplicate starts and unmounting during an active session.
- On the board, one single shot and one burst produced a completed four-photo session. A read-only esptool probe reset a second session with one saved image before `e`. The next boot marked it interrupted and refused a subsequent end command because no session was active.
- Read both manifests from the Mac's card reader. The complete manifest matched all four photo IDs and sidecars, and the interrupted session retained its one photo and sidecar without a completion list. All five 640×480 JPEGs decoded. Verified separate event IDs for the single shot and burst, and null wall-clock and heart-rate fields.

## Local gallery

- Pushed and verified the offline-session firmware commit `b093993` on public `origin/main`.
- Started the Django 5.2 gallery on `127.0.0.1:8000` and imported the real completed four-photo session from the FAT32 card as an owner-visible draft. The second import found the existing album. All four originals and downloads served byte-for-byte matches to their microSD files after owner sign-in. Anonymous requests for the album, originals and downloads redirected to sign-in.
- The SQLite database, originals and local credentials live under ignored `data/`. The interrupted session remains on the card.

## Local device sync

- Pushed the two gallery commits (`8b60ea2` and `4c8af83`).
- Started a LAN-only HTTPS device listener on port 8443. It requires a device bearer credential, rejects gallery routes, and stages each validated upload until the manifest is complete. Completed sessions appear as drafts in the loopback gallery.
- The HTTPS simulator exercised first uploads, a duplicate photo, incomplete finalization and completion retries. Temporary synthetic albums were removed after testing. Gallery and API automated tests passed.
- Added the Freenove `y` sync control. The firmware reads completed manifests and originals from microSD, connects to Wi-Fi for the transfer, checks the local HTTPS endpoint certificate and keeps the on-card files. Both the unprovisioned and Wi-Fi-enabled ESP32-S3 configurations built without warnings.
- Flashed the provisioned board. It captured a three-photo, 1,967 ms session and uploaded its originals and manifest over Wi-Fi and HTTPS with the microSD still in the board. All three uploads returned 201 on the first sync and 200 on a repeat. The live gallery served three decodable 640×480 originals in one owner-visible draft named “Wi-Fi sync bench test.”
- Device tokens, development TLS keys, Wi-Fi configuration and every captured image are ignored by Git.

## Polar H10

- Pushed device sync commit `a6b8984` to `origin/main`.
- Installed Bleak 3.1.0 with its macOS CoreBluetooth backend and verified the Mac Bluetooth controller is on. Added an explicit Polar H10 selector, standard Heart Rate Measurement decoding, and private CSV logs.
- Four logger tests passed. The nine-second simulated run produced five valid measurements, one malformed-packet event, one disconnect and four of nine fresh snapshots. The gaps and bad contact were injected to test logging. No Bluetooth scan, real sensor readings or wearable feasibility measurements were performed.
- The strap has not arrived. The next hardware step is a 15-second seated test on Simon before any supervised fitting on Pixel.

## Simulated heart-rate capture

- Pushed Mac logger commit `b62c591` to `origin/main`.
- Implemented and tested a rolling-median detector with a 30-second baseline warmup, sustained rise, cooldown and hysteresis. Native tests covered insufficient warmup, lost contact, stale samples and rearming.
- Replayed valid readings from the simulator CSV and a controlled rise on the connected Freenove using an accelerated clock. The board triggered once at simulated 36 seconds (111 BPM versus a 75 BPM baseline), with no duplicate burst despite a sustained high rate.
- The real bench session took 2.658 seconds. The board wrote three 640×480 JPEGs, spaced 700 ms apart, to microSD and synced them to a private local draft. All three files decoded and had one shared event ID. The metadata labels the trigger `synthetic_hr` and leaves the measured BPM fields empty. Physical H10 input remains untested.

## Direct Polar H10 receiver

- Pushed `3843fc8` to `origin/main`. Installed NimBLE-Arduino 2.6.1 and built and flashed the updated Freenove firmware without warnings.
- Added an explicit stored sensor ID, targeted BLE scanning, the standard Heart Rate Measurement subscription, and reconnection to the configured target. The receiver runs separately from camera and microSD operations. Simulated inputs and live BLE sessions have separate controls and provenance.
- Native tests passed for 8-bit and 16-bit measurements, contact flags, optional-field validation and detector behavior. On the board, live mode refused to start without an ID. A temporary test ID exercised scanning, rejection of simulated input in live mode, clean receiver shutdown and ID cleanup.
- Replayed the simulated rise on the updated board. One three-photo burst completed in a 2.522-second bench session. The three JPEGs decoded after syncing to the private local gallery and retained synthetic provenance. The microSD stayed in the board.
- When the H10 arrives, verify a subscription and live notifications in a short seated test on Simon before testing fit or heart-rate quality on Pixel. No real H10 connection has been tested.

## On-card heart-rate telemetry

- Pushed `92e00e6` to `origin/main`, then built and flashed the telemetry firmware without warnings.
- The Freenove appends session telemetry to `heart-rate.csv` on microSD. Simulated rows separate virtual time and BPM from measured values. The live-mode code records notice age and missing-signal gaps. The local manifest references the file and the completed row count.
- Accelerated bench replay wrote and read back 54 simulated rows and one three-photo burst. The final simulated input was recorded 3.299 seconds after the board session began. All measured BPM fields were empty. No photo upload was needed for this test.
- After a board reset, the completed CSV read back byte-for-byte over USB. A second session reset before finalization retained its sample and gap. The verified local CSV is under ignored `data/heart-rate/`. Real H10 telemetry remains pending delivery.

## Telemetry sync and gallery

- Pushed `690aaaf` to `origin/main`. Added authenticated HTTPS telemetry upload, digest and row-count validation, and completion checks. The gallery displays a heart-rate chart and offers an authorized CSV download for complete sessions.
- Replayed a 3.088-second Freenove bench session. Telemetry arrived on the first sync attempt. After transient Wi-Fi timeouts, repeating sync for the same session finished the three JPEG uploads and finalized one draft. The board CSV read over USB and the synced file matched byte-for-byte across all 54 simulated rows.
- Verified the local draft showed three photos, 72–111 simulated BPM and one burst trigger. Automated tests cover rejected malformed telemetry, duplicate uploads, ownership, missing telemetry and draft download permissions. Photos and CSVs stayed in ignored local storage and on microSD.

## Wi-Fi drop recovery

- Pushed `7d86324` to `origin/main`. The Freenove checks Wi-Fi before each attempt and automatically rejoins during an active upload. Transient HTTP and transport errors use bounded backoff and the same request payload, IDs and digests. The explicit session-end and sync controls still gate upload.
- In a 3.081-second simulated recording, the board wrote three photos and 54 telemetry rows. During upload the test shut off the Freenove's Wi-Fi after the API accepted the telemetry and again after it accepted the first photo. The board reconnected both times, resent those uploads, received HTTP 200 for both retries, and finalized without another sync command.
- Verified one local draft, three decodable JPEGs, and one CSV matching the card copy byte for byte. No captured media, telemetry or credentials were committed. A real H10 session remains untested.

## Automatic walk sync

- Pushed `7b21c9a` to `origin/main`. Ending a Polar walk or an automatic-sync bench session now stores the queue flag in the completed microSD manifest. The Freenove keeps Wi-Fi off while recording, checks only the configured home network while idle, and backs off when it cannot connect. After the server acknowledges completion, the board writes a durable receipt and retains the originals. Ordinary card-only bench sessions and legacy manifests remain manually syncable.
- Built and flashed the updated firmware. Ended a 3.386-second simulated walk without sending `y`. The board joined home Wi-Fi automatically and uploaded one private draft containing three decoded JPEGs and all 54 telemetry rows. The saved CSV matched the card copy byte for byte.
- Reset the board after ending a separate one-row session and before its first Wi-Fi check. The board found and uploaded the pending session on reboot and skipped the earlier session with a receipt. All photos and telemetry stayed off GitHub.

## Standalone walk button

- Pushed `d1b0bcc` to `origin/main`. Added a debounced hold-and-release gesture on the Freenove's onboard BOOT button, with RGB status for recording, simulation complete, queued, uploaded and fault. Native tests passed for boot holds, contact bounce, short taps and repeated deliberate presses.
- Flashed the Freenove and armed a one-shot synthetic session. Simon disconnected USB data, powered the board from the power bank, and used BOOT to start and end the walk. The local API received a completed session while the Mac had no Freenove serial port.
- Verified a single burst, three decodable JPEGs and 54 simulated telemetry rows in the private local gallery. The board recorded 39.329 seconds between the button actions. The photos and telemetry stayed off GitHub. A real Polar walk remains untested.

## Interrupted walk recovery

- Pushed `2835721` to `origin/main`. During a short simulated walk, used the USB serial bridge to reset the Freenove after it saved a three-photo burst and 38 telemetry rows. On reboot, the board marked the still-active session `interrupted`.
- Decoded all three 640×480 JPEGs directly from the microSD on the Mac. Their sizes matched the pre-reset log, and their sidecars identified the same burst in order. The card CSV matched all 38 rows read over USB after reboot, byte for byte.
- Confirmed the interrupted session had no upload receipt and created no transfer or draft in the local gallery. The photos and telemetry stayed off GitHub.

## Interrupted JPEG write

- Ran a separate bench firmware on the Freenove with Wi-Fi sync disabled and an isolated directory on the backed-up microSD. A simulated heart-rate rise triggered a burst. After 2.70 seconds of recording, the Mac reset the board with the third JPEG's staging file still open. The first 4,096 of 29,271 bytes had been flushed before the reset.
- On reboot, the board marked the session `interrupted`. Read back and decoded both finished 640×480 JPEGs on the Mac, verified their burst metadata, and checked all 37 simulated heart-rate rows. The third JPEG remained in its `.tmp` file at exactly 4,096 bytes. The test data stayed on the card and off GitHub.
- Restored the regular firmware, confirmed the camera and microSD were ready, and safely unmounted the card.

### Next bench action

Use a disposable card for the full-card check. Run a short live Polar H10 walk when the strap arrives. Reconfirm the serial path if the board has been reconnected.

```sh
cd ~/Projects/pixelcam
ls /dev/cu.*
port=/dev/cu.usbmodem5C930709901
.arduino/data/packages/esp32/tools/esptool_py/5.3.1/esptool --port "$port" --baud 115200 --no-stub flash-id
./tools/arduino build
./tools/arduino upload "$port"
./tools/arduino monitor "$port"
```

Send `c` for the first picture and `b` for the burst. Record serial output for camera ID, file sizes and timing. Send `u` before disconnecting the board and moving the card to the Mac reader. Decode and visually inspect the image locally.

## Gallery review and publishing

- Staff can mark favorites, choose the album card's cover, publish an album for signed-in viewers, and return an album to draft. Album, image, download, and telemetry access follow the same publication state.
- Verified both staff and viewer flows on a private database copy using two local sessions, one with telemetry. Decoded the selected original images, checked stored hashes, and verified the published telemetry download. All 10 gallery and device API tests passed.
- Migrated the live local SQLite database with existing publication states intact. Restarted the loopback gallery and LAN HTTPS device API. Photos and telemetry stayed off GitHub.

## Local Pixel Post preview and viewer invites

- Added staff-only email and MMS previews on the album page. Both use the selected cover and direct private album link. The email download has plain text, HTML, and a re-encoded inline JPEG. The MMS preview shows the JPEG attachment and caption.
- Added staff-issued, seven-day, single-use account invites and per-account email and MMS choices. Confirmed a viewer can save both channels when signing up and change them independently later. Destinations are saved for future verification.
- All 15 gallery and device API tests passed. Verified message rendering, the inline JPEG, and invite redemption using a private copy of the local gallery with an existing album. Photos and telemetry stayed off GitHub. No real messages were sent.

## Owner permissions

- Configured Simon’s existing account as the sole owner for album publication, viewer invites, and Django admin. Verified those controls on the running gallery. Automated tests cover denied publishing and invites for staff and other superusers, including attempts to publish through Django admin.

## Local Pixel Post outbox

- Album publication queues one durable dry run per active viewer and enabled channel. The album page and Django admin use the same transaction. Owner-only processing builds email and MMS payloads in memory and records their results in SQLite.
- Verified that repeat publication creates no duplicate jobs, preference changes and unpublishing cancel pending jobs, and an unreadable cover leaves MMS pending for review. All 22 automated tests passed.
- Completed three dry runs on a private copy of a local album using test viewer accounts. Applied the migration and restarted the local gallery. The test left the live publication states and queue intact. No real messages were sent. Photos and telemetry stayed off GitHub.

## Automatic Pixel Post dry runs

- The local worker polls SQLite every two seconds. Jobs use 30-second claims and up to three attempts, with two- and four-second backoffs for temporary read failures. Payloads are built outside the database transaction, and stale claims cannot record a second completion or overwrite cancellation.
- On a private copy of the gallery, published an album, terminated the worker after its first claim, and started a replacement. The replacement retried an injected transient MMS failure and recovered the interrupted job once its claim expired. Both jobs completed once. All 27 automated tests passed.
- Applied the worker migration, restarted the local gallery, and registered the worker with launchd for the current Mac login. Verified that launchd restarted the worker after it stopped. Its local configuration and logs are ignored by Git. No real messages were sent.

## Render hosting preparation

- Added HTTPS settings, private media checks, hosted login throttling, and a Render Blueprint with one web service and a persistent disk. Django's deployment check reported no errors. The reviewed warnings cover account-based throttling and HSTS scope.
- Validated the Blueprint against Render's schema. In a loopback simulation of Render's HTTPS proxy, Gunicorn accepted synthetic device uploads, anonymous image requests required sign-in, and the sibling worker completed two dry runs. Restarted against an independent SQLite and JPEG restore and verified the original access rules. Stopping the worker stopped the web process and caused the supervisor to exit with a failure.
- Simon approved hosting with a 30 GB disk, bringing the base estimate to $14.50/month. The owner and `pixelcam.myhill.net` DNS setup are in [the hosting guide](HOSTING.md).

## First live Render deploy

- Render deployed `a826060` as a single web service at `https://pixelcam.onrender.com` with a 30 GB disk mounted at `/var/data`. The first migration completed and the Pixel Post dry-run worker started.
- Verified the live HTTPS health check, the sign-in redirect, the secure CSRF cookie, HSTS, and rejection of a device request without a credential.
- Created the hosted `simon` account, saved the owner binding in Render, and confirmed Simon set his password. Added the Porkbun CNAME from `pixelcam` to `pixelcam.onrender.com` and confirmed it on authoritative and public DNS. `render.yaml` now declares the custom domain so Blueprint syncs preserve it.
- Render verified `pixelcam.myhill.net`, and a public HTTPS request validated the certificate for that hostname. Verified the health endpoint, HTTP-to-HTTPS redirect, sign-in page, secure CSRF cookie, and HSTS on the custom domain.

## Freenove sync to the hosted gallery

- Deployed canonical invite links and verified that an invite created through the Render hostname still uses `https://pixelcam.myhill.net/join/`. The test invite was rolled back without sending it.
- Provisioned a separate hosted Freenove credential, built firmware with trusted Google Trust Services and Let's Encrypt roots, and flashed the verified board. The existing Wi-Fi settings were reused from ignored local configuration.
- Ended a 3.211-second simulated walk. The board joined Wi-Fi and automatically uploaded one private draft with three 640×480 JPEGs and 54 simulated heart-rate rows. All three hosted JPEGs decoded, and the hosted CSV matched the microSD readback byte for byte. Verified that the album, images, and CSV require sign-in. No photos, telemetry, or credentials were committed.

## Hosted invite signup and owner review alerts

- Render deployed `e808145`. Through `https://pixelcam.myhill.net`, created and redeemed a single-use invite, saved both delivery preferences for a temporary viewer, and verified that reusing the invite failed. The viewer saw a published synthetic album and JPEG. The draft and its JPEG returned 404, and publication and invite requests returned 403. Signed-out album requests required sign-in.
- The hosted worker completed the email and MMS dry runs for the test viewer and queued one owner review text for a new draft despite a repeated device completion request. The owner text opened the canonical private draft URL after sign-in. Verified the downloadable email contained the link and an inline JPEG, and the MMS preview used a readable JPEG. Removed the temporary account, invite, device, albums, and synthetic files.
- Real email, MMS and owner SMS remain pending provider setup and a delivery test to verified recipients. Textbelt supports SMS with album links after activation. A cover-photo MMS still requires a provider that accepts personal use. No real notifications were sent.

## Link-only Pixel Post texts

- Simon chose link-only SMS for owner alerts and viewer notifications. Render deployed `2f360c3` with Textbelt disabled. Viewer signups record explicit text consent. The owner can verify the number in Django admin after confirming it with the viewer. An edited number requires fresh verification.
- Passed 33 gallery and device API tests and five hosted settings tests. Verified the Textbelt request against a mocked provider and checked that an ambiguous or interrupted live attempt is never replayed. The worker caps live attempts at 20 texts per UTC day.
- Repeated the canonical HTTPS signup and access test on the deployed revision. The worker completed the email, viewer SMS, and owner review SMS dry runs. Neither SMS had a provider ID. Removed the synthetic albums, photos, device, invite, and viewer. Textbelt key and URL approval, a verified owner number, and a live receipt test are pending. Email still needs a sender and live receipt test.

- Simon purchased 1,700 SMS credits and requested URL approval. Added `check_pixel_post_sms` so Render can check the configured key and test the owner message without sending or using credits. The command prints only the credit balance. Textbelt's public test key accepted a synthetic link payload, and 34 gallery and device tests passed. The preflight does not establish URL approval or carrier delivery.
- Render deployed `5eeadcc` and loaded the key and owner number. Verified sending was disabled, Textbelt accepted the hosted preflight in test mode, and the quota endpoint agreed with the purchased credits. No SMS was sent during preflight.

## First hosted live SMS attempt

- Simon reported URL approval and authorized a live test. Enabled Textbelt in Render and uploaded one synthetic JPEG with a half-second manifest. The deployed worker created one owner review alert. The draft link worked for the owner and required sign-in for an anonymous request.
- Textbelt explicitly rejected the alert and a controlled retry of the same job. The provider diagnostic pointed to URL policy or account restrictions. No provider message ID was issued and delivery was not verified. Left the synthetic album as a private draft and disabled its temporary device credential.
- Simon clarified that the URL approval request was still pending. Returned Render to dry-run mode while awaiting confirmation. The configured key matches the purchased credit balance, and the synthetic draft is available for the live test after approval.
- At Simon's request, retried the same owner alert once while automatic SMS remained paused. Textbelt explicitly reported a URL restriction. The draft stays private and ready for a test after approval.

## Preparing the first real H10 bench check

- Simon reported the Polar order was confirmed. Added the `v` serial command for a 20-second card-only live H10 check, with photo capture and auto-sync disabled for that session. The Mac runner sets the printed sensor ID, verifies subscription and usable samples, and reads the CSV back over USB into ignored `data/heart-rate/`. The Bluetooth subscription now waits for a descriptor response so NimBLE can pair when the H10 requires encryption.
- Built the Freenove ESP32-S3 firmware with the existing hosted sync configuration. Passed the native detector, parser and button tests, four Python logger tests, and serial fixtures for valid samples and no signal. The Mac did not detect the board over USB, so this build has not been flashed. Physical pairing and on-card readback are pending the strap and board connection.

## Album favorites filter

- Added All photos and Favorites views on the album page. Owners can set a cover or remove a favorite from the filtered view. Signed-in viewers can use the filter on published albums. The existing draft and photo review permissions apply.
- Passed 35 gallery and device API tests and five hosted settings tests. Deployed `890dce5` to Render and verified both filters and the displayed favorite over HTTPS. Removed the private synthetic test draft and its media after verification.

## Hide individual photos before publishing

- The owner can hide and restore an individual photo on a draft. A hidden photo is excluded from the shared album grid, favorites, cover, original and download routes. Hiding a selected cover clears that selection and uses a visible image for the gallery and Pixel Post. Owners can return a published album to draft to edit visibility.
- Passed 36 gallery and device API tests, including publishing a draft with a hidden favorite, trying its direct URLs as a viewer, and restoring it for a later publication. No photos or telemetry were committed.

## Swipe-through photo viewer

- Album photos open in a full-screen viewer with swipe or drag navigation, visible controls, keyboard arrows, and the current original download. Navigation follows the active All photos or Favorites filter. Owners see hidden-photo labels when reviewing a draft.
- Tested at a phone-sized viewport with an isolated gallery, including horizontal gestures, keyboard navigation, download selection, close and focus behavior, Favorites, and a viewer session after publishing a synthetic draft. Verified the viewer skipped the hidden frame and its original URL returned 404.
- Deployed `e0056f1` to Render with the photo visibility migration. At a phone-sized viewport on `pixelcam.myhill.net`, a temporary viewer opened a synthetic album photo and swiped to the next visible frame. The hidden original returned 404. Removed the synthetic album, photos, viewer, and test session after verification.

## Draft review in the swipe viewer

- The owner can favorite, hide, and restore a draft photo directly in the full-screen viewer. The grid and counts update as edits save. Removing the current favorite advances to a remaining favorite or returns to the empty Favorites view.
- Photos follow a horizontal gesture and slide into place on release. Buttons and arrow keys use the same directional transition. Reduced-motion preferences skip the animation.
- Tested in a phone-sized browser with synthetic photos, including both swipe directions, favorite and hide/restore actions, and removing photos from Favorites. The automated checks cover CSRF and existing owner/viewer permissions.
- Deployed `8962c67` to Render. Verified the fingerprinted animation asset and favorite, hide, and restore responses over HTTPS on a private synthetic draft. Removed the draft, photo, and test session afterward.

## Cross-album photo grid and metadata overlay

- The homepage switches between Albums and Photos. Photos shows a paginated grid in latest-import order and uses authenticated thumbnails. The library, thumbnails and originals share the album and hidden-photo permission checks.
- The swipe viewer has a toggleable Info overlay with the album, capture date when known, session time, image dimensions and size, and available trigger and heart-rate values. Simulated readings are labeled. Older photos with no capture timestamp show the import date.
- Passed 39 gallery/device tests and five hosted tests. Verified the grid, overlay toggle, and cross-album swipe with a viewer at a phone-sized viewport. Verified owner-only access to drafts and hidden photos and that album review still works with Info open.
- Deployed `153faa5` to Render. Verified the homepage tab, cross-album thumbnails, metadata, and viewer versus owner access on `pixelcam.myhill.net`. Removed the synthetic albums, photos, temporary viewer, and test sessions afterward.

## Draft review in Photos

- The owner can favorite, hide, and restore draft photos from the cross-album viewer. Review keeps the current photo and Info panel open. Hidden photos stay in the owner's grid with a Hidden badge. Published photos open without review controls in Photos.
- Passed 40 gallery and device API tests and five hosted settings tests. Verified favorite, hide, restore, and cross-album swipes at a phone-sized viewport using an isolated synthetic gallery.
- Deployed `2e575fb` to Render. Verified the new viewer script and favorite, hide, and restore over HTTPS on `pixelcam.myhill.net`. Confirmed each edit only changed the selected photo and removed the synthetic fixtures and test session afterward.

## Ready to Review queue

- The owner's Albums homepage lists ready drafts newest first with visible and hidden photo counts. Review opens the first visible photo in the swipe viewer, or the first hidden photo if every photo is hidden. Drafts without photos open their album page. Published albums leave the queue.
- Passed 41 gallery and device API tests and five hosted settings tests. Verified direct entry, swiping, hide and restore, counts, publication, and viewer access in a phone-sized browser with synthetic photos.
- Deployed `9ae1ce6` to Render. Verified newest-first ordering, counts after hiding, the swipe-viewer asset, and owner-only access over HTTPS on `pixelcam.myhill.net`. Removed the synthetic drafts, images, account, and sessions afterward.

## Owner sync status

- The owner can see each device's last authenticated sync check-in and a history of walk uploads with received photo counts. Recent incomplete uploads show Uploading, and uploads with five minutes of inactivity show Waiting to resume. Verified uploads link to the completed album. The page preserves older completed transfers and shows a check-in only once the device contacts the updated server.
- Passed 43 gallery and device API tests and five hosted settings tests. Used simulated HTTPS uploads to verify check-in, retries, photo counts, and completion. Checked the menu, status labels, and completed album link at phone size.
- Deployed `f6b8311` to Render. Verified the migration and owner access over HTTPS. A duplicate synthetic JPEG stayed at one received photo, and a separate simulated telemetry upload advanced from Uploading to Complete. Viewer access returned 403. Removed the synthetic uploads, device, viewer, and sessions. No notification jobs were created.

## Private gallery backup and restore

- Added an owner-only streamed backup with an online SQLite snapshot and its referenced photos and telemetry. The archive excludes active sessions and environment credentials. Restore verifies the database and media checksums in a new data directory, with the original owner binding and gallery visibility settings.
- Passed 44 gallery and device API tests, including the owner and CSRF gates, restored originals and telemetry, a failed integrity check, and preservation of an existing restore destination.
- Restored a synthetic archive into a new Mac data directory and started a fresh Django process against it. Both accounts could sign in with their original passwords. The viewer could open the published photo but could not access the draft, the hidden photo, or the telemetry.
- Deployed the backup page in `b2d03fb`. Verified owner access, signed-out and viewer restrictions, and CSRF enforcement over HTTPS on `pixelcam.myhill.net`. The live check did not export production data.
- Completed a separate production backup drill. Streamed the archive to the Mac over verified Render SSH, checked its size and checksum, and restored it into a new ignored local directory. Decoded all originals, parsed telemetry, and checked owner and viewer permissions on a disposable copy of the restored database. Revoked the temporary SSH key after transfer.

## Heart-rate sensitivity replay report

- Added an offline HTML report for Freenove telemetry and Mac logger CSVs. It runs the firmware's native detector, compares the current thresholds with alternative BPM and percentage rises, and shows predicted burst times and baselines. The firmware defaults are unchanged.
- The generated trace produced bursts at 83 and 129 seconds with the current thresholds, 37, 83, and 129 seconds with the more sensitive thresholds, and 129 seconds with the less sensitive thresholds. Contact loss produced no burst. Native detector tests and the ESP32-S3 firmware build passed. The board was not flashed.

## Draft burst review and cover selection

- Album grids group frames by capture event. The swipe viewer identifies the current burst and lets the owner set the cover on a visible draft photo from the album or Photos tab. Choosing a cover keeps the current photo and Info panel open.
- Passed 45 gallery and device API tests and five hosted settings tests. Verified the group layout at 390px and 320px, plus swiping, cover replacement, hiding and restoring, and publication from a phone-sized browser with synthetic images. The signed-in viewer saw the selected cover and only the visible frames.
- Deployed `0802576` to Render. An HTTPS test on `pixelcam.myhill.net` verified two synthetic bursts, the deployed viewer script, and cover selection from both the album and Photos. The second draft retained its cover. Viewer access and hidden cover selection were rejected, and the synthetic drafts, images, account, and sessions were removed.

## Heart-rate timeline and sharing

- Chart markers and text links jump to the first accessible frame in a matched capture event. Simulated traces use the recorded virtual trigger time. Polar traces match a single eligible heart-rate event between triggers. Unmatched triggers show no photo link, and the chart identifies missing and unusable readings as gaps.
- The publish form has separate choices for chart and per-photo heart-rate details, and for CSV downloads. New drafts default to private telemetry, and the migration preserves both kinds of access for previously published albums. The direct CSV route enforces the saved choice.
- Passed 47 gallery and device API tests and five hosted settings tests. Verified legacy migration behavior in an isolated database and checked both modes on a phone-sized browser with a simulated session. A chart tap opened the matching photo, chart-only sharing denied the CSV URL, and CSV-only sharing downloaded the synthetic file with the chart absent.

## Gallery navigation and branding

- Added a compact dropdown menu, a camera mark and favicon, and refreshed gallery layouts and album cards. Draft titles open album pages, and tapping an individual photo opens its frame in the swipe viewer. Any signed-in viewer can copy or share a published album link. It continues to require PixelCam sign-in.
- Album date labels use the recorded walk start or the earliest available photo timestamp. Albums without either display a labeled import date. The Freenove firmware currently writes null wall-clock timestamps for its offline captures.
- Passed 49 gallery and device API tests and five hosted settings tests with freshly collected assets. At 320 and 390 pixels, verified menu dismissal, logo and favicon, album and photo navigation, both date labels, viewer link copying, and the sign-in requirement for link recipients.
- Deployed `2710954` to Render, including the heart-rate timeline migration from `7125cb8`. Verified the logo and favicon, signed-in album sharing and its sign-in requirement, title and photo links, recorded and fallback dates, and the timeline on `pixelcam.myhill.net`. Removed the synthetic draft, JPEG, telemetry file, viewer, and sessions.
- The built-in ImageGen output was resized into `server/gallery/static/gallery/pixelcam-mark.png` and `server/gallery/static/gallery/pixelcam-favicon.png`.

> Use case: logo-brand. Create one production-quality symbol for PixelCam, a private dog-walk photo journal. Design a very simple flat camera mark in the existing journal palette: one deep pine-green rounded tile (#254735), an ivory camera aperture inside, and a tiny warm apricot accent (#dfa271) if it helps. Use a bold, slightly geometric shape with subtle pixel-step character; keep just one focal element and very few details. Center it in a square with a small transparent margin around the mark and rounded corners. High contrast and instantly recognizable at 16 pixels for a browser favicon. No wording, letters, lettering, text, dog imagery, scenery, gradients, 3D, outlines around the tile, sheen, shadows, texture, or mockup. A polished standalone app-icon brand mark on genuine transparency.

## Viewer access to invitations

- Every signed-in account can open **Menu → Invite a viewer** and create a seven-day, single-use signup link. The result page supports copying the link and native sharing when available. The recipient creates a viewer account with access to published albums.
- Passed 50 gallery and device API tests and five hosted settings tests. Verified a viewer can create and copy a link at phone size, a signed-out recipient can create an account, and a used invite cannot be redeemed again.
- Deployed `7b925dc` to Render. Verified viewer-generated canonical signup links, CSRF enforcement, successful viewer signup, draft restrictions, and rejection of a reused invitation over HTTPS. Removed the temporary accounts, invite, and sessions.

## Dog silhouette brand mark

- Added a floppy-eared dog in profile inside the camera lens on both the PixelCam header mark and the browser favicon. The header asset is 128×128 and the favicon is 32×32. Both have transparent corners.
- Visually checked the favicon at 32 and 16 pixels. Passed 50 gallery and device API tests and five hosted settings tests. A fresh hosted static build generated new fingerprints for both assets.
- Resized the built-in ImageGen output into `server/gallery/static/gallery/pixelcam-mark.png` and `server/gallery/static/gallery/pixelcam-favicon.png`.

> Use case: logo-brand. Edit the supplied PixelCam mark. Preserve the pine-green rounded square, warm ivory camera body, stepped top, tiny apricot shutter square, centered framing, and genuine transparent margin. Replace the segmented shutter inside the camera with one large, bold, unmistakable solid pine-green dog head and neck silhouette in right-facing profile on the ivory lens face. Give the dog a clear nose, pronounced muzzle, and one floppy ear shape, using very few broad contours. Keep one simple lens circle around the dog if it does not compete with the silhouette. Make the dark dog shape occupy most of the lens so it is recognizable at 16 and 32 pixels. Flat, clean shapes and strong contrast. No text, facial lines, fur texture, gradients, drop shadows, extra decorations, or mockup. Export one square app mark with transparent outer corners.

- Deployed `cb06314` to Render. Verified that the live sign-in page references the updated header and favicon and that both HTTPS assets match the committed PNGs.

## Animated Albums and Photos switch

- The selected segment glides between Albums and Photos while the gallery content slides in the same direction. Both tabs keep their usual links, server-rendered pages, and browser history. Reduced-motion settings disable the animation.
- Verified both slide directions in Chromium at 320px and WebKit at 390px against an isolated gallery with synthetic images. Checked Back, photo pagination, opening the swipe viewer, viewer access, and reduced motion. Passed 50 gallery and device API tests and five hosted settings tests with fresh static assets.
- Deployed `74a9d0f` to Render and verified that both fingerprinted stylesheets served over HTTPS on `pixelcam.myhill.net` match the release.

## Pixel Post delivery history

- Added an owner-only history under **Menu → Pixel Post history** and linked it from each album's Pixel Post preview. It lists review alerts and viewer notifications newest first, with their album, channel, account, preview or live mode, queue time, and current status. The page is read-only and uses the existing outbox records.
- Passed 52 gallery and device API tests and five hosted settings tests. At phone widths, verified both pages of history, album and preview links, and that viewers cannot see the menu item or open the page. The dry-run worker processed synthetic owner SMS, viewer SMS, and email jobs. A simulated uncertain live result stayed untouched and no real messages were sent.
- Deployed `7fb5a5d` to Render with live SMS disabled. Verified over HTTPS that signed-out access redirects to sign-in, the history response prohibits caching, and the deployed stylesheet matches the release. The synthetic dry-run and role tests used an isolated gallery.

## Owner SMS approval recheck

- The support thread in the Workspace inbox had no approval reply. The hosted no-send preflight passed with 1,700 credits.
- With Simon's approval, attempted one live owner-only SMS using the existing private synthetic draft while automatic sending remained disabled. Textbelt rejected the request for a URL restriction and returned no message ID. The no-send preflight still reported 1,700 credits afterward.
- Textbelt support subsequently confirmed that URL sending is enabled for the key.
- On the next authorized owner-only test, Textbelt accepted the private synthetic draft link and the carrier reported delivery. One credit was used, leaving 1,699. Automatic sending remained disabled.

## Offline capture dates

- The firmware records a boot ID and monotonic walk start. It records UTC on the card when the device has already synchronized, or uses the first home Wi-Fi clock from the same boot to recover start, end, and photo times during sync. The inferred answer is saved on microSD before upload, so retries and later reboots use identical metadata.
- Older sessions and walks that lost an unanchored clock retain the labeled import date. The card importer uses either the recorded timestamps or the saved clock resolution. Elapsed capture and heart-rate offsets are preserved.
- The pinned ESP32-S3 build, the native clock test, and 54 gallery and device API tests passed. A simulated three-second walk with three timed frames retained its dates through registration, photo, and completion retries. Physical board verification is tracked separately.
- On the Freenove, a short simulated walk saved a three-photo burst and 54 telemetry rows while Wi-Fi was off. After reconnecting, the firmware saved the recovered UTC start time on microSD. The value survived reboot, and the isolated device API stored the same timestamp to the millisecond and received all 54 telemetry rows byte for byte.
- Intermittent network clock acquisition and HTTPS timeouts left the bench transfer incomplete. Verification of per-photo dates after physical sync remains open. All 68 gallery and device API tests passed, including timestamp retries and card import.
- Follow-up probes from the Freenove returned HTTP 200 from the hosted health endpoint and from an isolated local HTTPS listener with 20 KB test uploads, with Wi-Fi sleep both on and off. The previous clock deadline restarted SNTP before lwIP's receive timeout could advance past an unresponsive server. The firmware now starts SNTP once per Wi-Fi join, allows 27 seconds for clock acquisition, and allows eight seconds per HTTPS connection, handshake, and response wait.
- With the first clock server deliberately unreachable, the Freenove acquired time after 16.7 seconds on a retry. The 3.48-second simulated walk finished uploading automatically to the isolated gallery after transient failures. Verified the exact start and end times and all three photo offsets, decoded the three JPEGs, and matched the 54 telemetry rows byte for byte against microSD. The patched hosted firmware was restored after the test.
- On `pixelcam.myhill.net`, the Freenove captured one 3.63-second simulated walk, acquired the clock after 17.5 seconds, and uploaded all three JPEGs and the telemetry. Transport timeouts delayed finalization. The same saved session completed automatically with a temporary bench build using alternate clock servers, longer network timeouts, and Wi-Fi sleep disabled. Retries reused the original IDs without duplicate photos or telemetry. The hosted draft retained the exact walk and per-photo UTC timestamps and all 54 telemetry rows matched microSD byte for byte. The test's owner-review SMS was cancelled before dispatch, the temporary safeguard was removed, and automatic texts stayed enabled. The standard hosted firmware was restored and booted with the camera and microSD ready.
- The standard firmware now uses the tested networking settings and keeps a pending-sync marker on microSD. On a retry, it sends the completion manifest first and uploads only photos or telemetry that the server reports missing or invalid. An already complete session needs only the completion acknowledgment.
- Built and flashed `a71482c`. The native clock test and 71 gallery and device API tests passed. On `pixelcam.myhill.net`, one 3.611-second walk produced three JPEGs and 54 telemetry rows. Clock acquisition needed retries. After the first photo was accepted, the board was deliberately restarted. It then used the existing registration and telemetry, uploaded the two missing photos, and finalized automatically. A second completion check sent no files. The hosted draft's photo timestamps and telemetry matched the device, the test alert recorded zero send attempts, and the temporary safeguard was removed. The standard firmware stayed on the board.
- Some public NTP addresses timed out even while the Mac could reach other addresses for the same service. The firmware now tries Cloudflare first and gives each configured provider eight seconds while keeping the same Wi-Fi association. It uses the ESP-IDF SNTP completion event and waits for a fresh time sample before resolving dates for a walk from the current boot. On the Freenove, deliberately blocking the first source reduced the measured failover from 20.001 seconds with the old sequence to 9.380 seconds with the new policy. The normal-order cold probe took 2.972 seconds.
- Built and flashed `103f6ef`. The native clock test and 71 gallery and device API tests passed. One 3.315-second simulated hosted walk acquired UTC in 1.686 seconds from its first time source and used one Wi-Fi join. It finalized automatically after one HTTP registration retry. Verified three decoded JPEGs, the exact walk and per-photo capture timestamps, and all 54 telemetry rows byte for byte. The private draft's test alert recorded zero send attempts, the temporary safeguard was removed, and ordinary automatic texts stayed enabled. The updated standard firmware remained on the board.
- The previous registration retry was ESP32 HTTPClient error `-5`, which means the connection was lost while waiting for the response headers. Render's application log recorded the successful HTTP 201 retry. The initial request did not appear in that log, and edge request logs were unavailable to localize the closure further. Sync now reuses the verified HTTPS connection after fully reading each acknowledgment. It drops failed connections and logs the error, elapsed time, and Wi-Fi signal.
- Built and flashed `3b2dfcb`. All 71 gallery and device API tests passed. A 3.413-second hosted walk registered on its first attempt and completed all six requests on one HTTPS connection. Verified three decoded JPEGs, their UTC capture timestamps, and all 54 telemetry rows byte for byte. The test alert recorded zero send attempts, its temporary safeguard was removed, and ordinary automatic texts stayed enabled. The updated firmware remained on the board.

## Walk notes

- The owner can add, edit, or clear a plain-text note of up to 1,000 characters on each draft. The saved note appears on the album page for signed-in viewers after publication. Returning an album to draft makes the note private again.
- Passed 70 gallery and device API tests, five hosted settings tests, and a draft-to-published flow in iPhone-sized WebKit. Deployed `67a610b` to Render, verified migration `0015_album_walk_note`, and checked owner and viewer access with a rolled-back fixture that queued no messages.

## Walk titles and capture-month browsing

- Dated walks get an editable title based on the capture day and time, such as “Saturday evening walk.” Existing titles remain as saved, and dated drafts offer the owner the suggested title from Rename album. Simulated heart-rate runs keep their test label.
- Albums can be filtered by capture month, including an unknown-date option when dated and undated albums are present. The journal defaults to Eastern time for browsing, title suggestions, and capture labels. `PIXELCAM_JOURNAL_TIME_ZONE` can set another IANA time zone.
- Passed 56 gallery and device API tests. Verified a walk around a UTC month boundary uses its local capture month, viewers cannot see drafts through the filter, and repeated sync preserves a manually edited title.

## Draft cover suggestions

- The owner can request a cover suggestion for a draft. PixelCam ranks visible frames by detail and exposure, skips unreadable originals, and opens the suggested frame in the swipe viewer. An explicit choice saves the cover.
- Passed 57 gallery and device API tests and five hosted settings tests. Verified suggested titles, capture-month filtering, cover suggestion and selection, and viewer access in WebKit at 320 and 390 pixels using synthetic photos.
- Deployed `b55932a` to Render and verified the public HTTPS health check and release stylesheet on `pixelcam.myhill.net`. On the deployed release, a rolled-back synthetic fixture verified generated and editable titles, capture-month filtering and the import-date fallback, and owner-only cover suggestion and selection. Automatic SMS remained off and the Freenove test stayed paused.

## Mobile menu dismissal

- The header toggle shows **Close menu** while the menu is open. Outside pointer input dismisses the navigation or album share popover, including taps on plain page content. Escape returns keyboard focus to the toggle.
- Verified background taps, pointer input without a click, the close toggle, and normal navigation and sharing in iPhone-sized WebKit. Verified outside clicks and Escape in desktop Chromium. Passed 57 gallery and device API tests and five hosted settings tests.
- Deployed `a2745d0` to Render. Verified the new owner menu markup on the deployed service and the matching fingerprinted JavaScript and CSS over HTTPS. Automatic SMS remained off.

## Owner approval for viewer signups

- A valid single-use invite creates an inactive viewer account and preserves its signup delivery preferences. The linked request appears under the bound owner's **Menu → Viewer requests**, with the inviting account when known. The owner can approve or decline. An approval activates the account, and a decline leaves it inactive.
- Existing accounts retain their current access, and unused links remain redeemable as approval requests. Creating invites is still available to signed-in viewers. Requests send no notifications.
- Passed 59 gallery and device API tests and five hosted settings tests. Verified that pending applicants cannot sign in or open published photos by URL, owner approval requires CSRF, and unrelated staff and superusers cannot review requests. An iPhone-sized browser exercised signup, approval, and sign-in with a synthetic viewer.
- Deployed `9d3b3e7` to Render and verified migration `0013`. The live signup and owner route passed HTTPS checks. On the deployed release, an isolated synthetic applicant was blocked from a published JPEG until the bound owner approved the request. Confirmed secure sign-in and the JPEG after approval. Rolled back the fixtures and confirmed automatic SMS remained off.

## Album ZIP downloads

- Album pages offer ZIP downloads for visible originals and visible favorites. The files follow album access rules, and hidden frames and heart-rate files are excluded from both selections, including owner downloads. A missing original or changed selection returns an error before an archive is served.
- Passed 63 gallery and device API tests and five hosted settings tests. Downloaded and decoded both published ZIPs and an owner draft ZIP in phone-sized WebKit using synthetic photos. Checked that draft permissions, photo visibility, and favorites changes control the download links and archive contents.
- Deployed `87ff47c` to Render. Verified the production HTTPS sign-in gate for both ZIP selections and the updated stylesheet. A rolled-back hosted fixture confirmed the exact JPEG contents of both archives, exclusion of hidden and telemetry files, and draft access restrictions. Automatic SMS remained off.

## Manage viewers

- The owner can list active viewers and cancel unexpired unused links under **Menu → Manage viewers**. Revoking a viewer disables their account, clears their active sessions, and cancels pending Pixel Post jobs that have not started a live send. Existing notification history stays available.
- Passed 66 gallery and device API tests and five hosted settings tests. Verified owner-only and CSRF-protected controls, preservation of unrelated sessions and used invites, and denial of sign-in, gallery, media, and ZIP access after revocation. A phone-sized WebKit test verified both management actions and failed signup with a canceled link.
- Deployed `7de765d` to Render and verified migration `0014`. A rolled-back hosted fixture verified owner-only controls, active-session revocation, pending-job cancellation, and denial of signup using a canceled link. Public HTTPS checks confirmed the management and synthetic draft routes require sign-in. Automatic SMS remained off.

## Published Pixel Post SMS test

- Simon confirmed receipt of the owner review text and access to its draft link. A separate, approved test viewer opted in using the same confirmed number. Verified that an authenticated viewer could open the published synthetic album but could not open the private draft.
- Sent one published-album SMS through Textbelt with automatic sending paused. Textbelt accepted it and the carrier reported delivery. The remaining balance was 1,698 credits.
- Deactivated the test viewer and cleared the test delivery number after the send. The synthetic published album remains available to signed-in accounts to verify the received link.

## Automatic Pixel Post SMS enabled

- Simon authorized automatic sending after the owner and published-album tests passed. Confirmed that no live SMS jobs were queued or running and no viewer numbers were both verified and opted in before enabling Textbelt in Render. The current application revision restarted successfully with the existing 20-text daily limit.
- Verified live SMS settings and an empty live queue after restart. The no-send Textbelt preflight still reported 1,698 credits. Earlier dry-run entries remain previews.
- Replied in the original Textbelt support thread from Simon's Workspace account to ask about a dedicated sending number for the low-volume private gallery, including availability, fees, and setup.

## Phone verification in Manage viewers

- Manage viewers shows each active viewer's text opt-in and verification state. The owner can confirm a number and verify it from that page. Django admin uses the same verification logic, so existing verification remains valid.
- Verification rejects numbers that changed since the owner loaded the page, numbers without viewer consent, and numbers already verified on another account. Verification does not send a message or create an outbox job.
- Passed 68 gallery and device API tests and five hosted settings tests. At phone width, verified all three display states, the owner-only verification action, and preservation of existing verification. The automated test confirmed that the next publication queues an eligible viewer text.
- Deployed `6ea1f97` to Render. Verified the live stylesheet and sign-in gate over HTTPS. A rolled-back hosted fixture confirmed that only the owner can verify a consenting viewer and that verification queues no text. Existing admin verification remained valid, and automatic SMS remained on.

## Automatic published-album SMS delivery

- Published a one-image synthetic album through the normal publication path with automatic SMS enabled. The test queue was limited to the authorized verified, opted-in viewer. The automatic worker submitted it on its first attempt, and Textbelt reported carrier delivery.
- Confirmed the album link requires sign-in over HTTPS. The synthetic JPEG stays in private hosted storage. The album has no telemetry.
- Returned the test album to draft after delivery was confirmed. Verified that the owner can still open it and that the viewer can no longer access either the album or its photo. Automatic SMS remains enabled for future walks.

## Pixel Post email sender setup

- Pixel Post can send individual emails through Resend after the sender is verified and automatic email is enabled. Deliveries require a viewer to opt in and the owner to confirm the address in Manage viewers. Each email has a private album link, an unsubscribe link, and a resized cover when available. Existing outbox previews stay in preview.
- Passed 78 gallery and device API tests and five hosted settings tests. Verified email selection, the automatic switch, provider response handling, repeat-send prevention, and unsubscribe with synthetic payloads and a mocked provider.
- Deployed `806705b` to Render and verified migration `0016`, the HTTPS health and sign-in pages, and production settings with automatic email off, zero live email jobs, and live SMS enabled.
- Added the DKIM TXT and two sending CNAMEs in Porkbun and verified all three against the four authoritative nameservers. Simon confirmed that Resend verified `post.myhill.net` and saved the sending key in Render.
- Render applied the sender configuration. With automatic email off, Resend accepted one authorized sender test. Simon confirmed receipt, the inline image, and the gallery sign-in link. See [sender setup](HOSTING.md#verify-the-pixel-post-email-sender).
- Simon authorized automatic email for verified viewers who opted in. Enabled it in Render and verified the restarted service. Two active viewers had opted in, neither had a verified email address, and no live email jobs were pending. Existing previews stayed in preview and regular SMS remained enabled.

## Upload diagnostics

- Owner Sync Status shows the most recent stage to make progress and the last reported retry stage, reason, and time. Duplicate requests preserve the progress timestamp. The Freenove reports retry information on its next ordinary upload request without adding requests during healthy uploads.
- Passed 79 gallery and device API tests, including simulated dropped photo acknowledgement, resumed progress, and a repeated completion. The provisioned ESP32-S3 firmware compiled. Physical validation of the updated firmware is still pending.

## Private test walks

- The firmware's `x` serial control marks a test session on microSD and syncs it through the normal upload endpoints. The Freenove requires the server to acknowledge the private test flag before sending files, including when it resumes an upload. The owner-only test albums stay private and queue no Pixel Post jobs. The microSD importer preserves the flag.
- Passed 81 gallery and device API tests and five hosted settings tests. Simulated uploads covered photo and telemetry retries, test registration and completion, private media access, and zero email or SMS jobs with both channels enabled in the test. Built the provisioned ESP32-S3 firmware. The build has not been flashed to the board.
- Deployed `9454210` to Render and verified both migrations. A private synthetic upload over production HTTPS showed an interrupted photo upload and telemetry progress, then resumed and finalized one album without duplicate files. Verified the owner could open the JPEG, viewers could open neither the album nor its media, and publication was blocked. The test queued zero messages. Removed the synthetic fixtures after verification. Regular SMS stayed enabled and automatic email stayed off.
- Flashed and verified the `9454210` firmware on the Freenove. One 708 ms private test walk saved a VGA JPEG and three simulated heart-rate samples to microSD. The firmware deliberately dropped Wi-Fi after telemetry and photo acceptance, retried both with HTTP 200, and finalized the same private draft in 38.3 seconds. The hosted JPEG decoded and the telemetry matched microSD byte for byte. The owner saw **Complete** and **Photo upload · Test connection drop** for the walk in Sync Status. A signed-in viewer could access neither the album nor its media, and the walk queued zero Pixel Post jobs. The card was safely unmounted.

## Publish preview and quiet publishing

- The owner opens **Publish preview** from an eligible draft to review its cover, visible and hidden photo counts, chart and CSV sharing, and the number of verified viewers eligible for a new email or text. The preview uses the same recipient selection as the outbox. **Publish quietly** applies the sharing choices and skips Pixel Post.
- Passed 83 gallery and device API tests and five hosted settings tests. At a 390 px browser width, verified the selected cover, counts, and independent telemetry choices on a synthetic album. Quiet publishing left its isolated outbox empty. Normal publishing created two email jobs and one SMS job, with no worker running and zero send attempts.
- Deployed `8556f24` to Render. Both publication tests passed again in an isolated test database on the deployed build. Verified the owner preview and anonymous sign-in gate on the hosted service. Production email and SMS remained enabled, and no test messages were sent.

## Private test walks on the Albums page

- The owner can expand **Private test walks** beneath **Ready to Review**. Completed tests appear newest first with cover links and photo counts. The section disappears when empty. Publication, sync and notifications are unchanged.
- Local Python 3.13.18 and Django 5.2.20 passed 84 gallery and device API tests, five hosted settings tests and four logger tests. No model changes. Hosted settings still report axes.W006 for username-only lockout. No production or board changes tested in this slice.

## Smart photo selection

- The owner’s unfiltered draft view recommends a clear, well-exposed frame in each eligible burst and flags low detail, dark, bright, unreadable and visually similar frames. Picks are advisory and exclude hidden photos. No automatic edits.
- Passed 85 local gallery and device tests including synthetic JPEGs, access checks and recalculation after hiding the pick. Thresholds still need real walk validation.

## Pixel’s Highlights

- The Highlights tab shows visible favorites from ready, published walks to signed-in users. A five-second slideshow loops across walks. A ZIP export rechecks visibility after staging. Drafts, hidden frames and test walks are excluded for every role.
- Passed 87 gallery and device API tests plus five hosted settings tests. Confirmed automatic advance and pause in a browser with three synthetic JPEGs. No migrations. No production fixtures or messages.

## Deployment and camera health

- Render deployed `ee4a0df` including private test separation, smart picks and Highlights. After a transient restart response, verified the health endpoint, the deployed stylesheet for both features and anonymous sign-in redirects for Highlights and its ZIP. No production test walks or messages were created.
- Added owner-only camera health to Sync status. Historical uploads supply firmware, outstanding uploads and successful sync time. Optional storage and Wi-Fi readings are recorded on valid session registration, including idempotent retries. Missing readings are never inferred from other devices. The USB power bank charge must be checked directly.
- Applied device_api.0004 locally. Passed 89 gallery and API tests, five hosted settings tests, four Python logger tests and four native C++ tests. Simulated registrations exercised low and zero space, large capacities, invalid data, retries, old firmware and device isolation. No physical measurements yet.
- Render deployed `aa2d0bc` and logged a successful camera health migration. Verified production health, matching static CSS and anonymous redirects for sync, Highlights and the ZIP. Owner functionality was tested locally with synthetic fixtures.
- Restored Arduino CLI 1.6.1 and the pinned toolchain with `./tools/arduino install`. Compiled the ESP32-S3 sync branch in an isolated sketch copy with dummy configuration using the build flags in tools/arduino. The build used 1,463,473 bytes flash and 75,336 bytes of global memory. Do not flash the synthetic build. No USB board detected. Reprovision local sync configuration, build with `./tools/arduino build`, verify the port and confirm before uploading. Check storage and signal after a private test registration.
