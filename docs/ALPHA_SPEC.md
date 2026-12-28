# PixelCam — complete local Codex handoff

**Date:** December 27, 2026 (Eastern time)  
**Owner:** Simon Myhill (GitHub: `smyhill`)  
**Project:** PixelCam — See what makes their heart race.  
**Status:** Hardware delivered according to Simon; no physical tests or implementation verified. Private repository not yet created.  
**Audience:** Local Codex CLI agent running on Simon's Mac.

This is the authoritative consolidated alpha brief. It combines the December 3 alpha spec, Phil's December 26 hardware handoff, the December 26 Myhill domain coordination response, and the latest conversation. Newer hardware and milestone decisions supersede old XIAO-specific assumptions. No separate files are required to begin. Preserve any existing useful work if you discover it. Do not restart discovery or build an enterprise platform.

**Updated Pixel Post decision:** Simon selected Textbelt SMS with sign-in-protected album links for owner review alerts and viewer notifications. This supersedes the MMS attachment requirement below. Email still includes the cover image. See [current hosting setup](HOSTING.md#enable-pixel-post-texts).

## 0. Start here — instructions to the local Codex agent

Simon switched from a remote ChatGPT/Codex session because the shell was Linux and could not access his Mac's USB hardware. Remote shell test successfully created/deleted an isolated Git repo and committed a test file without approval prompts. GitHub CLI was installed remotely but unauthenticated; the browser was signed out. No GitHub repository was created. Do not assume any remote shell changes exist on the Mac.

**First task:** verify the local execution environment, create the private GitHub repository, and get one real JPEG from the Freenove camera onto microSD and inspect it on the Mac. Then create the smallest local gallery ingest slice. Work independently on software while awaiting physical steps or the H10.

Suggested commands, verify paths and actual tools before assuming availability:

```sh
# Run on Simon's Mac; create/use dedicated project folder.
mkdir -p ~/Projects/pixelcam
cd ~/Projects/pixelcam
uname -s                         # expect Darwin for local execution
pwd
git --version
gh --version
gh auth status                   # expect authenticated as smyhill
gh api user --jq .login
git status --short --branch      # may report not a repo yet
# Inspect existing repository before creating anything:
gh repo view smyhill/pixelcam --json nameWithOwner,isPrivate,url
```

If the repo exists, verify private visibility and ownership and reuse it. If not, and authentication is verified, Simon has authorized creation of a private repo:
```sh
gh repo create smyhill/pixelcam --private --description "PixelCam: heart-rate-triggered dog camera and private photo journal"
git clone https://github.com/smyhill/pixelcam.git ~/Projects/pixelcam
```
The clone example assumes the destination exists but is empty. If the handoff is already inside that folder or it contains local work, instead initialize Git in place after inspection, set the intended remote, and preserve files; never overwrite or force-push. Distinguish authentication/network failures from a missing repo. If not authenticated, ask Simon to complete `gh auth login` locally; never solicit tokens or passwords in chat. Confirm with `gh repo view smyhill/pixelcam --json nameWithOwner,isPrivate,url` and report the verified URL. Use main branch and a small first commit. Simon authorized repo creation; confirm before first remote push if authorization is unclear. No other repository changes.

Check if a local Codex CLI is installed, Python 3.12-compatible tooling, Arduino/PlatformIO, and serial access. Prefer already-installed tools. If Simon elects to start with automatic approvals/full access, he can run `codex --sandbox danger-full-access --ask-for-approval never` from the project folder; it is broad machine access, not required for every task, and cannot bypass macOS hardware permission prompts. Use reasonable care and do not weaken unrelated OS security. Ordinary project edits, tests and dependency installs can proceed autonomously. Ask for physical connection/help, unclear consequential choices, paid services, real messaging, DNS/public exposure, and destructive or risky operations. Confirm before flashing the actual connected board initially; identify the serial port and target first. Never touch unrelated projects/devices.

Create `AGENTS.md` with concise durable operating rules, `docs/ALPHA_SPEC.md` with this brief, `README.md` with setup/test commands, and `docs/STATUS.md` with verified checkpoints, outstanding gates and next action. Use `docs/HARDWARE.md` for board/sensor IDs, pin map, power and fitting notes. Update as work proceeds; repository becomes source of truth. Do not place secrets, household Wi-Fi credentials, private photos, serial logs containing credentials or personal recipient details into Git.

## 1. Mission and scope

Build a personal alpha for Pixel, Simon's approximately 50 lb dog. A small, removable chest camera on his existing Dog Friendly Co. harness captures stills when heart rate rises, stores offline on microSD during a walk, then syncs an explicitly ended session. A private, inviting mobile-first gallery for Simon, Catherine and family shows walk albums, original images, favorites, sorting, and session stats. Pixel Post sends a selected interesting image plus a link to the album via opt-in email, native text (MMS), or both.

Optimize for shortest path to real photos; reliable, comfortable, fun, inexpensive and minimal maintenance. A modest cloud/messaging monthly cost is acceptable if it avoids a home server. Good still quality for web and eventual 1080p/4K TV viewing. Avoid video/audio, GPS, native phone app, external accelerometer, custom PCB, multi-tenancy, commercial compliance/product packaging, Kubernetes, Terraform, Redis/Celery, ML, or unnecessary services. Potential future product is inspiration only, not an alpha constraint. HR rise is an experimental trigger, not a validated inference of emotion or medical monitoring.

Success: one ordinary supervised walk without internet or user intervention mid-walk; interesting images survive power/network interruptions; session syncs once, gallery private and accessible from iPhone/Android; owner reviews/publishes and manages recipients/featured photo; opted-in recipients individually receive a native MMS and/or email with actual image plus private album link. No app install, no dedicated texting phone. Real notification delivery on iPhone and Android remains a gate. Explicitly distinguish physical results from simulated tests.

## 2. Current choices and open gates

| Area | Decision |
|---|---|
| Camera board | Freenove ESP32-S3 Camera Board Kit FNK0085, red PCB, N16R8 (16 MB flash, 8 MB OPI PSRAM), onboard camera and microSD; verify board revision and sensor |
| HR | Polar H10 with Pro Strap, XS–S recommended; delivered size and dog feasibility unconfirmed |
| Motion | HR only first. Optional H10 proprietary PMD accelerometry later; no separate accelerometer purchased |
| Firmware | Arduino C++ / PlatformIO preferred; NimBLE-Arduino, Espressif camera, SD_MMC; adapt any existing compatible work and pin tested versions |
| Server | Python 3.12, Django 5.2 LTS latest patched release, Gunicorn, WhiteNoise for static only |
| UI | Django templates, CSS, minimal JS, mobile-first; no frontend pipeline initially |
| Storage | SQLite + private image/thumbnail files on persistent disk; Pillow |
| Hosting | Local first; one paid Render web service and mounted disk proposed; not provisioned |
| Domain | pixelcam.myhill.net, same-origin browser gallery and /api/v1/ device API |
| Email | Fake adapter first; proposed PixelCam <pixelcam@myhill.net>, sender and credentials not configured |
| MMS | Provider-neutral interface, real provider pending personal-use eligibility, fees, actual media delivery and consent/opt-out support |
| Outbox | Durable SQLite outbox and one supervised polling worker in same deployment |
| Repo | Private smyhill/pixelcam, monorepo; creation requested, not yet done |

Gates: actual board compile/flash and real JPEG on SD; H10 contact/continuity on Pixel; secure offline/sync persistence; safe mount and suitable power; cloud approval, private gallery; opt-in text provider + real delivery. Do not treat any gate as passed merely because software compiles.

## 3. Hardware inventory and bench work

### What has been ordered

Simon reports the Amazon packages arrived today (December 27); contents and actual hardware IDs still need checking. Prior Amazon cart subtotal eight items $112.78 before taxes and extra data cable; do not treat as final receipt.

| Item | Status / use |
|---|---|
| Freenove FNK0085 red PCB ESP32-S3 WROOM N16R8 kit | Ordered $22.95. 16 MB flash, 8 MB PSRAM, BLE/Wi-Fi, two USB-C ports, camera connector, microSD. Kit likely includes OV2640 2 MP, 1 GB microSD, USB-A reader, USB-A–C cable; verify actual sensor. |
| Patriot LX 32 GB microSDHC | Class 10/U1, FAT32 check; use included 1 GB card first if available. |
| USB-C card reader | Oyuiasle reader; inspect JPEGs on Mac with no USB-A. |
| USB-C data cable | Added separately; use correct programming port. |
| INIU 10,000 mAh 45 W power bank | Bench only at normal 5 V USB, not final wearable battery. |
| AstroAI 2000-count digital multimeter | Low-voltage/continuity checks. |
| Breadboards | Two 830-point and two 400-point solderless. |
| Jumper wires | 120-piece M/M, M/F, F/F. |
| Velcro ties | 100 reusable 6-inch ties, temporary cable management/mockup only. |
| Polar H10 + Pro Strap | Ordered separately directly from Polar Dec 26; Simon reported PayPal confirmation but no merchant confirmation. Delivery not verified; do not duplicate order. |
| Existing Dog Friendly Co harness / Mac | Available. Earlier ESP32s not readily available; do not assume MetroBoard Pi is spare. |

No confirmed purchase of separate autofocus module, enclosure, raw LiPo, charger, or external IMU. Simon discussed craft supplies for removable camera-angle experiments at Michaels; actual purchases not confirmed. Existing tape/craft knife/cutting mat in Syracuse; phone can measure angle. Inspect on hand, no further purchase until a concrete need.

### Board pivot and camera choice

Old Seeed XIAO ESP32-S3 Sense SKU 113991115 is **not** the selected board, backordered and hard to source; do not reuse its GPIO map or battery charging assumptions. Adafruit MEMENTO 5MP autofocus was considered too large (~63×63 mm). M5Stack Unit CamS3 5MP U174-B (~40×24×11 mm, 11 g, 2592×1944, ~88° FOV, fixed focus, 5 V supply, no integrated LiPo charger) remains compact optional alternative, camera driver must be for PY260 not old 2MP U174. Previously around $17.50; verify if needed.

Optional modular AF candidate: Arducam New Mega 5MP SPI Autofocus B040101 (older B0401 distinct), roughly $35, ~33×33×17 mm, 2592×1944 JPEG, ~69° diagonal FOV, six-pin SPI+power, onboard buffer, ESP32 SDK. Not assumed plug-and-play. Verify actual SDK, GPIO, voltage/3.3V logic, power budget, SDMMC conflicts. Not the OV5648 USB webcam or arbitrary OV5640 ribbon module. Do not purchase until included sensor is tested. Resolution and AF alone do not guarantee good motion shots. Wide fixed-focus may be preferable.

Freenove manufacturer reference board mapping (verify against actual revision and driver before wiring):
```text
SIOD=4, SIOC=5, VSYNC=6, HREF=7, XCLK=15, PCLK=13
D0..D7=11,9,8,10,12,18,17,16
SDMMC 1-bit: CMD=38, CLK=39, D0=40
GPIO35–37 reserved by OPI PSRAM; USB 19/20; avoid casually using strapping pins 0/3/45/46.
```
CH343 programming port vs native USB/OTG: identify physically and confirm with manufacturer docs; check macOS serial detection before installing an official driver if necessary. Camera pins including PWDN/RESET and power behavior must come from actual vendor profile. Start equivalent vendor example if helpful. Record actual detected chip, flash, PSRAM and sensor ID; no XIAO-specific flags. Verify appropriate partition, OPI PSRAM and flash settings in PlatformIO/Arduino.

### First bench session (H10 not required)

1. Inventory; photograph board if helpful; inspect connectors, use USB-C data cable, compare Mac serial ports before/after connection. No Pi needed.
2. Compile minimal board-specific sketch, confirm serial logs, chip/flash/PSRAM and sensor detection; confirm upload port before flashing. Record versions and exact build/upload commands. Compilation is not physical verification.
3. Initialize camera in JPEG, SVGA/XGA initially; manual serial command captures one image to FAT32 microSD. Inspect via reader on Mac, decode JPEG and visually inspect. Safely unmount card before removal; avoid removing powered/in-use card.
4. Capture short 3-image burst ~500 ms apart; record sizes, shutter/latency, PSRAM, SD writes. Test higher resolution only after stable. Compare indoors/outdoors stationary/moving, framing, field of view, blur, low light and TV appearance. Use non-private fixtures for repo.
5. Add explicit session start/end and offline JPEG/manifest/event IDs; synthetic HR or manual triggers while sensor unavailable. Mark synthetic clearly; manual events have no fabricated real HR. Test reboot/recovery/full or absent card with safe fixtures.
6. Send a simulated or actual non-private sample completed session to local Django API; verify album, private permissions, retries and dedup.
7. Untethered USB power bank at ordinary 5V; observe idle auto-off and capture stability, heat and runtime. Bench only, never attach bare electronics or oversized bank to Pixel.

### Mount / angle experiments and electrical safety

Start with a removable mockup off-dog: rounded, rigid, lightweight base, soft padding, secure hook-and-loop attachment, adjustable foam wedges/spacers or other removable angle shims. Measure angle on phone; start roughly horizontal then empirically test several small upward/downward tilts against actual dog-eye/chest framing. Strap must not pinch, obstruct gait or harness leash hardware, expose sharp fasteners, create dangling loops, or allow chewing/reaching the battery. Keep lens clear, test stability and field of view stationary then in short supervised motion only once enclosure/power are safe. No adhesives permanently on harness unless Simon approves. Never place bare PCB, power bank/wires or unsecured battery on Pixel.

No raw LiPo connected to Freenove: earlier 3.7 V 1000–1200 mAh battery suggestion was XIAO-specific. Determine measured current, runtime, voltage regulation and compatible protected battery/charger/connector only after bench tests; verify polarity and connector/charge safety with meter and manufacturer docs. No charging while worn, no exposed electronics, loose wires, sharp edges, reachable batteries, excess heat, or water exposure. Stop if uncomfortable, rubbing, unstable, or distress. Short supervised wear only; vet advice if unsure of safe fit. Not medical equipment.

## 4. Repository/workflow conventions

```text
pixelcam/
  AGENTS.md
  README.md
  .gitignore
  .env.example
  firmware/             # PlatformIO + Arduino, actual Freenove profile
  server/               # Django project, templates, static, tests
  tools/                # Mac HR logger, session simulator
  docs/
    ALPHA_SPEC.md
    HARDWARE.md
    STATUS.md
  render.yaml           # only when deployment is ready
```

Keep small vertical slices, pin tested dependencies and commands. Local ignored `data/`, production storage root `/var/data`. Use synthetic test fixtures. No unnecessary paid infra, live notification sends, DNS changes, public media, or secret provisioning without owner approval. Make small commits. Do not fabricate results. Record version, physical vs simulated test status, blockers, next required user action. No need to build web feature breadth before first real image.

## 5. H10 feasibility experiment (when delivered; independent of bench and server)

Pixel's measured chest circumference is 29 inches / 73.7 cm. Polar Pro Strap XS–S fits 62–82 cm; M–XXL 71–118 cm. XS–S recommended, verify delivered size. Strap encircles chest just behind forelegs with electrodes contacting chest near heart, away from harness rub, not a leg. Test on Simon first, then Pixel only under supervision, comfortable fit, ordinary rest/walking/sniffing. Fur may interfere; moisten electrodes per manufacturer guidance. If contact poor stop and revisit fit; never shave or overtighten for signal. Polar Flow can help spot-check if available, but the BLE logger is the reproducible engineering tool.

Implement `tools/log_heart_rate.py` using Bleak on macOS: discover H10, connect explicitly to selected device, subscribe to standard Heart Rate Service 0x180D / Measurement 0x2A37, parse flags, 8/16-bit BPM, contact status when exposed, and optional RR intervals. Log timestamp, monotonic timestamp, BPM, contact flag/unknown, RSSI only if obtainable, disconnects and sample age into CSV. CLI includes selection, output path, and optional behavior annotations. Document macOS Bluetooth permissions. Handle disconnects cleanly. Test sensor on a human first, then on Pixel with normal safe activity and brief supervised fitting; moisten electrodes per manufacturer instructions if appropriate, no shaving. Use normal rest, walking, sniffing, treats, ordinary greetings; do not provoke fear or exertion. A displayed number alone is not validation; inspect dropouts, implausible jumps and consistency. Compare to a safe independent reference if available; if confidence is poor, stop before investing in full wearable or claim of reliable detection.

Proposed gate: 10–15 minutes of normal walking with at least 90% of seconds having a recent plausible HR sample (within 3 seconds), no repeated clearly artifactual jumps, and acceptable comfort; this is an engineering screening target, not clinical validation. Record observations. If the H10 fails, keep building website using synthetic data, and revisit sensor fit or a canine-specific option with owner input.

### Optional motion experiment

H10 supports raw accelerometer data through Polar's proprietary PMD BLE protocol. Standard HR characteristic does not carry acceleration. Begin only after the HR-only vertical slice works. Consult official Polar BLE SDK docs; use supported PMD control/data characteristics or a verified existing library for the actual firmware revision. The official mobile SDK is Android/iOS, not an Arduino library. Try 25 Hz or 50 Hz, log axes and timestamps, derive rolling RMS or variability of gravity-removed acceleration over 2–5 seconds. Align with HR and labeled activity. Keep motion fields nullable, track missing data, and do not gate photography on the motion stream by default. Motion is context, not proof of emotion. A sensor on the torso does not directly measure lens motion. If a separate camera IMU becomes demonstrably necessary, consider LIS3DH over I2C; no purchase yet.

## 6. Firmware behavior

Use clear states: boot/recover -> ready -> recording -> finalizing -> syncing -> ready/safe to power off. Independent BLE reconnects and storage errors must not erase an active session or queued files. Keep Wi-Fi disabled during capture if practical; sync explicitly after the session ends. Start with serial debug commands on the bench. For wearable tests choose a deliberate button/control only after verifying free GPIO and avoiding boot/strapping conflicts. A long press or other deliberate action prevents accidental closure; an LED distinguishes waiting, recording, sensor unavailable, syncing, success/error. Document exact controls when hardware is confirmed. Do not infer session end solely from Wi-Fi association. On reboot, recover and close interrupted sessions as incomplete or resumable; never silently mark them complete.

- Pair with a configured H10 identity; do not connect to random nearby monitors. Subscribe to standard BLE HR measurements and handle malformed packets, contact flags (when supported), missing samples and reconnects.
- Capture JPEG directly, start at 800x600 or 1024x768, tune toward 1600x1200 only after verifying memory, image quality and write latency. Disable microphone/audio. Initialize vendor camera driver with actual sensor and board pinout; enable PSRAM when supported. Keep camera ready if power and heat allow; measure time-to-first-photo and avoid lengthy startup delay after trigger.
- Detector initial tuning: median of recent 3–5 valid samples; 60-second robust rolling baseline using prior valid samples, excluding active spikes/cooldown, with a warmup of at least 30 valid seconds. Trigger when smoothed HR exceeds baseline by 30% and at least 15 BPM for ~2 seconds of fresh readings; reset/rearm with hysteresis (e.g. 15% above baseline), cooldown >=15 seconds. No repeat triggers on sustained high HR until rearmed. Include a debug/manual capture mode for testing only. These are adjustable experiment parameters, not validated canine thresholds.
- Capture three frames, approximately 500 ms apart, starting as soon as possible. A burst is one event. Save individual image IDs, event ID, HR/baseline, sample age, optional motion summary, monotonic offset and timestamps. Record periodic HR telemetry (about 1 Hz) locally, including gaps. Never fabricate HR for manual captures or absent data.
- Use stable randomly generated UUIDs for session, event and photo. Persistent session directory: manifest, per-photo JPEG/metadata, telemetry CSV, completion state. Write temporary files, close/flush, rename and recover on boot; keep pending images until server acknowledges durable storage. Persist finalization manifest containing expected photo IDs/count; handle full SD, power loss and corrupt files visibly. Do not delete an unacknowledged image. Retain local data until session completion is acknowledged, then clean up according to documented policy.
- Clock: synchronize via SNTP when online, store session boot-time/monotonic offsets. If wall time unavailable or lost across reset, mark `captured_at` null/uncertain, never substitute current upload time as actual capture time. Server records received time separately; show relative timeline when needed. TLS must validate hostname/certificate; don't use insecure mode to bypass time validation. Reconnect Wi-Fi and establish valid clock before HTTPS upload.
- Configuration: local ignored secrets file or serial provisioning (owner only); home SSID/password, server HTTPS base URL, random device credential, paired sensor ID. No credentials in source, logs or repo. Do not hardcode actual home data into sample config.
- Upload one image per request, streaming if practical; use bounded retries with exponential backoff + jitter. Handle 401/403 and conflicting IDs as operator-action errors, 429/5xx/network failure as retryable, and invalid payload as explicit error. Leave queue intact. Document measured battery runtime; 2 hours is a target, not a promise.

## 7. Server data model

Single household only; no multi-tenant machinery. Use Django's built-in User, groups and staff/owner permissions. Suggested models (adjust names if simpler):

- `Device`: UUID, name, hashed random high-entropy token, enabled, last_seen_at, firmware_version.
- `Session`: UUID, device FK, started_at nullable, ended_at nullable, status (recording/uploading/ready/published/interrupted), expected count, final manifest, featured_photo nullable FK, completed_at, published_at, optional duration/telemetry file. Device ownership of sessions enforced.
- `CaptureEvent`: UUID, session FK, BPM nullable, baseline nullable, motion summary nullable, trigger source (hr/manual), offset_ms.
- `Photo`: UUID, event FK, private file path, SHA256, dimensions, burst_index, captured_at nullable, offset_ms, quality score, hidden/deleted status. Thumbnail file separate.
- `Favorite`: user + photo, unique constraint.
- `Recipient`: name, optional linked User, enabled. Website access and notification subscription independent; an unregistered subscriber may receive a photo attachment but must log in to access album.
- `Subscription`: recipient, channel EMAIL/MMS, normalized destination, enabled, consented_at, verified_at, opted_out_at; unique channel/destination (or enforce no duplicate active destinations). MMS numbers E.164; validate addresses.
- `Delivery`: session, subscription, channel/destination snapshot, status, attempts, retry_at, claim/lease timestamp, provider ID, error summary, sent_at; unique (session, subscription). Snapshot featured image ID or stable rendition, recheck current consent and enabled status before sending. Do not silently redirect queued deliveries to changed addresses.

Use migrations, FK constraints and transactions. SQLite WAL, busy timeout and short writes; test concurrent worker/web activity. Enforce image access permissions and published status at all routes including thumbnail/download. Staff can see drafts; authenticated family can see published non-hidden photos. No public registration. Default secure sessions and owner-managed accounts; Django admin sufficient for initial controls.

## 8. Versioned device API

JSON response bodies, stable errors and documented contract. Device bearer auth independent of Django session auth; CSRF exemption limited to these token-authenticated endpoints. Use TLS only. Token stored hashed; constant-time verification, avoid secrets in URL/logs. Enforce device/session ownership, payload limits, validation and rate controls. IDs supplied by device and stable through retry.

- `POST /api/v1/sessions/`: JSON `{session_id, started_at, firmware_version}`; idempotently creates session. A session may be registered only at upload time after offline recording.
- `POST /api/v1/captures/`: multipart JPEG `photo` plus JSON `metadata`: `{session_id,event_id,photo_id,heart_rate_bpm,baseline_bpm,trigger_source,offset_ms,captured_at,burst_index,motion_rms,sha256}`. Optional values nullable. Server validates actual JPEG using Pillow, size (initial 3 MB), dimensions/pixel count (initial <= 8 MP), IDs, digest, bounds and consistency. Never trust filename, content type or supplied storage path. Write temp file then atomic rename into private deterministic path on same disk; persist metadata transactionally. Acknowledge only after image and DB state are durable; repair/reconcile orphan files or missing rows on retries. Same ID + same content/immutable metadata returns success; conflicting content or wrong device returns error. Respond 201 first time, 200 on valid retry. Do not accept additional unexpected IDs after finalization.
- `PUT /api/v1/sessions/{id}/telemetry/` (optional in first slice): bounded CSV/JSON with timestamps/offset and HR/motion validity; replace idempotently only when consistent. Telemetry absence does not block publishing unless declared required in final manifest.
- `POST /api/v1/sessions/{id}/complete/`: `{ended_at,duration_ms,expected_photo_ids,expected_photo_count,telemetry_expected}`. Compare exact unique photo IDs and count with valid durable files; if missing, return 409 with missing IDs. Completion must be idempotent, immutable after acceptance. Empty sessions are valid but do not notify. Mark ready and enqueue processing (or worker discovers ready sessions). Respond successfully only after durable manifest commit. Repeated complete never republishes or creates duplicate jobs. If unexpected extra images exist, surface conflict rather than quietly discarding.

Use stable JSON response e.g. `{status: "stored", photo_id: "..."}`. Include integration tests for duplicate/conflicting requests, interrupted writes, partial completion, missing/extra images, authentication failures, clock uncertainty and corrupt files.

## 9. Website and photo processing

Mobile-first, image-led journal: login, latest session home, chronological session albums with dates, album detail and full-screen lightbox, original image view/download, gallery, favorites, preferences. Provide useful sorting (newest/oldest, highest heart-rate rise when data exists, favorites), session/date filters and graceful handling of missing data. Keep controls intuitive on phone and desktop, accessible, and suitable for future TV viewing; no IoT-dashboard aesthetic. Session shows duration, count of events/photos, reliable peak HR if available, timestamp or relative offset. Optional HR chart when telemetry exists; don't make it a blocker. Use friendly design (warm neutrals, restrained green accents, image-led layout), not an IoT dashboard. Make it easy to navigate from an album link through login back to the intended album (validate redirect targets).

Django admin: owner creates accounts and recipient list, manages device credential, retries failed jobs, hides/deletes photos, selects featured image, reviews/publishes albums and controls automatic publishing and notification budget. Provide meaningful empty states. Use signed-in routes for all image files (including originals/thumbnails). WhiteNoise only for static assets. Use safe file paths and don't expose `/var/data` as a public media root.

Worker generates thumbnails and featured rendition, ranks candidates using relative HR rise, sharpness (e.g. variance of discrete Laplacian on resized luminance), exposure/clipping. Suggested weights 50/30/20 normalized within session, reject unreadable/obviously poor frames; no claim that this identifies subject matter. If HR missing, rank on image quality. Featured image manually overridable before publish. Start review-first by default for real photos; owner can enable auto-publish once satisfied. If no usable image, do not send a blank MMS; flag for review. Use Pillow re-encoding to strip unnecessary metadata from outbound rendition and downsize to provider limits.

## 10. Pixel Post

Publish a complete album and create one durable outbox job per active consented/verified subscription in a transaction. Email and MMS are independent. Recipients can enable either/both/neither; owner can manage or invite recipients, but do not send unconsented messages. Include recipient preferences page, email unsubscribe token, and MMS STOP/HELP handling according to approved provider requirements (honor opt-outs immediately, including queued jobs). Send individually, never group text. Email includes text + HTML, embedded MIME image (CID) and direct private album link. MMS includes short caption, actual JPEG attachment via provider and direct private album link. Photos embedded in messages can be copied/forwarded and processed by providers; show that in settings.

Define simple adapter interface `send(delivery, message) -> provider_result`; implement `ConsoleAdapter`/fake, SMTP email and a real MMS adapter only after provider selection. Default dry-run in dev/test. Provider-specific transient/permanent error handling, timeouts, configurable retries, daily/monthly cap, and verified test-send target. Do not log destinations, secrets or image bytes unnecessarily. For media-URL APIs, provide short-lived high-entropy signed URL restricted to featured rendition only; confirm provider fetch timing/retries, expiration and that original/gallery URLs remain private. Do not make entire photo storage public. If supported, prefer direct media upload.

MMS provider decision gate: confirm US personal friends/family automated messaging allowed, registration/verification, actual attachment support for iPhone/Android, sender number, inbound opt-out, total fees. Twilio's US personal-use registration restrictions mean it is not selected by default. Never misrepresent use as business. No dedicated phone or paid messaging setup without approval. If no approved provider, deliver email, keep MMS disabled/pending, and document blocker; the rest remains usable. User has expressly requested native texts, so email alone is not full acceptance.

Worker: single Django management command polling SQLite every few seconds; claim jobs transactionally with lease, send outside transaction, update result; bounded backoff and lease recovery. For an ambiguous send timeout after provider might have accepted, reconcile using provider idempotency/status if available; otherwise mark uncertain for owner review rather than blindly resend. SMTP cannot guarantee exactly-once delivery. Store accepted/sent/delivered distinctly where supported. Do not promise native banner visibility (phone notification settings/carrier behavior control that).

## 11. Cloud deployment and security

Render Starter paid web service, 30 GB persistent disk `/var/data`: SQLite DB, private original photos, thumbnails, telemetry. Estimate $7 compute + $7.50 storage per month before taxes and usage overages. Verify the price shown in the Render account when provisioning. Use local development first, then default Render HTTPS hostname for smoke testing; final public HTTPS entry is pixelcam.myhill.net. No domain purchase. One instance only; no separate worker service, because Render disk is accessible only to attached service. `start.sh` should run migrations at runtime on mounted disk (not build), start Gunicorn and worker as sibling processes, handle TERM/INT, reap child processes, fail/restart on unexpected child exit; use one worker and small web concurrency. Use a health endpoint with no private data. Test restart and persistence. Attached disk implies brief deploy downtime. Local dev uses same models/files with `data/`, console adapter and Django runserver plus separate local worker.

Config via environment: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=false`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `PUBLIC_BASE_URL`, `DATA_DIR`, email settings, MMS provider credentials, limits, and explicit dry-run/enable flags. Set secure cookie flags, proxy HTTPS settings (only trusted proxy), host/CSRF configuration, login throttling (Django Axes or equivalent), and run `manage.py check --deploy`. Keep dependencies patched. Restrict upload and image size, avoid XSS/open redirects, enforce auth and admin permissions, and test anonymous media requests. Device token hashing and rotation. Backups: use SQLite online backup API (not raw live DB copy), include media and manifests, allow owner download/export to independent storage, document restore test; Render snapshots alone are not a complete independently verified backup. Set disk usage alerts or admin display. No audio/GPS. Do not expose strangers'/private photos automatically until owner chooses auto-publish. No external photo recognition services.

### Myhill.net domain coordination (December 26 snapshot)

The companion domain agent confirmed the proposed topology fits existing infrastructure. Public DNS snapshot at that time: Porkbun authoritative NS `maceio.ns.porkbun.com`, `fortaleza.ns.porkbun.com`, `salvador.ns.porkbun.com`, `curitiba.ns.porkbun.com`; simon.myhill.net CNAME `smyhill.github.io.`; root MX `smtp.google.com.` preference 1; no record returned for root CAA, pixelcam.myhill.net A/AAAA/CNAME/CAA, or wildcard CNAME. Domain registered Dec 22; Workspace active and test mail sent/received Dec 22, according to companion handoff. Snapshot is not a current zone audit. No dynamic app host identified.

Keep existing public Astro/GitHub Pages repo `smyhill/myhill-site` independent. Optional later curated PixelCam portfolio entry, approved images only. One PixelCam Django app origin with public HTTPS endpoint but authenticated private gallery/API. No separate API subdomain or gateway. Once Simon approves cloud provisioning, verify prices, service and persistent volume; add custom domain in Render, then exact CNAME given by Render at Porkbun (recheck existing records/CAA; no wildcard). Preserve nameservers, MX, existing site DNS and root SPF/DKIM/DMARC. Verify HTTPS, site, mail and gallery. Consider disabling default onrender.com hostname only after domain works. Do not guess DNS target. Host-only secure cookies, correct ALLOWED_HOSTS/CSRF_TRUSTED_ORIGINS/proxy HTTPS setting, PUBLIC_BASE_URL=https://pixelcam.myhill.net. Don't share cookies across myhill.net; CORS unnecessary for same-origin.

Workspace: proposed sender PixelCam <pixelcam@myhill.net> if available. Alias availability, sending identity and authentication not checked. Alias is not login or scoped credential. Prefer low-cost dedicated least-privilege transactional sending identity, or verify Workspace SMTP/relay/OAuth with approved scope. Never store Simon's primary mailbox password or broad account access. Verify From, DKIM/SPF/DMARC alignment, return-path, replies and port restrictions. Prior notes suggest paid Render permits SMTP 465/587, port 25 blocked; recheck current docs. If sender DNS needed scope narrowly/preserve existing mail. No alias, credential, sender DNS or messages created. Family need not have Workspace accounts. Real MMS separately pending. No home server required.


## 12. Milestones — revised order as hardware is now available

| Milestone | Acceptance |
|---|---|
| 0 — Local setup | Darwin verified, private repo created or reused, Git status and tool versions, docs/checkpoint established. |
| 1 — Camera bench | Actual Freenove compile/flash, camera ID, manual JPEG saved to SD and visibly decoded on Mac. Burst metrics; local bench USB power. |
| 2 — Offline session | Explicit start/end, multiple images, durable manifest, no invented HR, recovery and storage-error tests. |
| 3 — Local gallery | Django authentication, device API, simulator posts sample album, authorized browser views/downloads, mobile UI, sorting, favorite and draft/publish path. Automated tests. |
| 4 — H10 proof | Mac BLE logger; human verification then supervised Pixel test; engineering gate report. Parallel with steps 1–3 when sensor arrives. |
| 5 — HR firmware | BLE central, H10 identity, relative-baseline detector, events + burst, persistent telemetry, reconnect and offline tests. |
| 6 — Pixel Post local | Featured scoring/owner selection, recipient preferences, fake MMS and email outbox, consent, retry, opt-out tests. |
| 7 — Approved cloud slice | One persistent service, device HTTPS sync, private domain, authenticated family users on phones, restore test; no changes without Simon approval. |
| 8 — Wearable | Safe power/enclosure/angle mount, brief supervised ordinary walk, real images, sync and gallery. Real opted-in email/MMS delivery only after provider and owner approval. |
| 9 — Optional motion | H10 accelerometry experiment only if evidence suggests value; no new external IMU by default. |

**Today's immediate target:** not a polished app, but a real JPEG in hand, a reproducible bench checkpoint, and if time permits a local ingested album. Work on simulator/BLE logger independently if hardware is blocked. Report exact next physical action Simon needs to take. Keep the old spec's acceptance criteria but prioritize first tangible result.

## 13. Testing and definition of done

Automated: Django unit/integration tests for authentication, session ownership, anonymous media denial, upload idempotency and conflicting files, completion manifest, favorites and hidden images, image validation/scoring, email/MMS channel independence, consent/opt-out, retry/uncertain state, budget caps, worker restart and queue recovery. Firmware native tests for detector, parser, cooldown, missing/stale samples and persistent manifest recovery; compile actual board target, document any physical tests not run. Simulator creates a session and three JPEGs, retries one, verifies incomplete close fails, uploads remaining and closes twice; assert only one album and one job per active channel. Use test recipients only.

Manual: H10 signal feasibility; camera framing/latency and burst quality; SD/reboot/no-Wi-Fi recovery; battery runtime/heat and mount comfort; actual cloud sync; private gallery on phone; verified notification receives image/link and opens correct album after authentication. Aim for several genuinely interesting photos on a normal walk, not merely high capture count. Track false positives, sensor dropouts and blurry frames. Record what passed and what remains open. Stop tests if dog is uncomfortable.

## 14. Reference documentation (verify current versions before hardware wiring or paid decisions)

- Freenove FNK0085 manufacturer: https://store.freenove.com/products/fnk0085
- Official C/Arduino docs: https://docs.freenove.com/projects/fnk0085/en/latest/fnk0085/codes/C/Preface.html
- Freenove repo/examples: https://github.com/Freenove/Freenove_ESP32_S3_WROOM_Board
- Espressif camera: https://github.com/espressif/esp32-camera
- Polar H10 product docs: https://github.com/polarofficial/polar-ble-sdk/blob/master/documentation/products/PolarH10.md
- Polar Pro Strap: https://www.polar.com/us-en/products/accessories/polar_pro_strap
- Canine HR monitoring feasibility context: https://pmc.ncbi.nlm.nih.gov/articles/PMC10366876/ and https://pmc.ncbi.nlm.nih.gov/articles/PMC6022057/
- NimBLE-Arduino: https://github.com/h2zero/NimBLE-Arduino
- Django deployment checklist: https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/
- Render persistent disks: https://render.com/docs/disks
- Render domain config: https://render.com/docs/custom-domains
- Render pricing: https://render.com/pricing
- Render outbound connections: https://render.com/docs/outbound-connections
- Workspace aliases: https://knowledge.workspace.google.com/admin/users/add-or-delete-an-alternate-email-address-email-alias
- Workspace app sending: https://knowledge.workspace.google.com/admin/gmail/send-email-from-a-printer-scanner-or-app

## 15. Definition of a useful handback

At the end of each work checkpoint report: local environment and private repo verified or blocker; changed files/commit IDs; exact build/test/upload commands; toolchain versions and detected hardware; which automated, simulated and physical tests passed/failed/not run; image output/quality observations if available; outstanding gates, safety observations and next action. Do not claim remote work was run locally. Keep all real photos and credentials out of source control. Do not pay for services, change domain/email, send real notifications or buy more hardware without Simon's approval. Keep the alpha fun and focused on Pixel.

**Owner's first prompt to local Codex:** Read this entire file and inspect the local workspace. Treat it as the current specification, preserve any existing useful work, create the private smyhill/pixelcam repo as authorized, verify local Mac access, and proceed with bench milestone 1. Ask me only for necessary physical actions or meaningful decisions; make safe independent progress whenever blocked. Record status and do not claim hardware tests that you haven't actually performed.
