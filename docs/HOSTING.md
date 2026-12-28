# Host PixelCam on Render

## Deploy the gallery

1. Sign in to Render, connect GitHub, and open the [PixelCam Blueprint](https://render.com/deploy?repo=https%3A%2F%2Fgithub.com%2Fsmyhill%2Fpixelcam). Use `main` and leave the Blueprint path as `render.yaml`.
2. Review the plan and apply it. The Blueprint specifies one 512 MB web service and a 30 GB persistent disk mounted at `/var/data`. The base estimate is $14.50/month on the Hobby workspace before tax, usage overages, or extra domains. Use the price shown in your account when approving it. [Render pricing](https://render.com/pricing)
3. Wait for the service to show **Live**. Visit its `onrender.com` address and check that the sign-in page loads and `/healthz` returns `ok`. The first deploy starts with an empty database. Pixel Post uses dry runs.

Render generates the Django secret. The build installs pinned dependencies and collects static files. Startup initializes SQLite WAL mode and applies migrations on the persistent disk before running Gunicorn and the dry-run worker together. Source pushes and deployment approvals are separate so a push to `main` can be reviewed before a deployment restarts the service. [Render persistent disks](https://render.com/docs/disks) · [Render deploys](https://render.com/docs/deploys)

## Create the owner account

Open the service’s **Shell** tab in Render and run these from the service root. Enter your password at the prompt and keep it private.

```sh
umask 077
python server/manage.py createsuperuser --username simon
python server/manage.py shell --verbosity 0 -c 'from django.contrib.auth import get_user_model; print(get_user_model().objects.get(username="simon").pk)'
```

In the Render service’s **Environment** settings, add `PIXELCAM_OWNER_USER_ID` with the number printed by the second command. Save and deploy the environment change. This binds publishing, outbox management, and Django admin to that account. [Render Shell](https://render.com/docs/ssh)

## Add the domain

1. The Blueprint adds `pixelcam.myhill.net`. Under the service’s **Settings → Custom Domains**, copy the CNAME target Render gives you.
2. In Porkbun’s DNS records for `myhill.net`, add a CNAME with host `pixelcam` and that exact target. Only edit the record for the PixelCam subdomain. [Porkbun DNS instructions](https://kb.porkbun.com/article/231-how-to-add-dns-records-on-porkbun)
3. Return to Render, verify the domain, and wait for its TLS certificate. Open `https://pixelcam.myhill.net/` on your phone, sign in as the owner, and test an invite with a fixture account. Use the custom domain when creating family invites. [Render custom domains](https://render.com/docs/custom-domains)

## Verify and maintain the service

- Verify an anonymous visitor is asked to sign in. A fixture viewer should see published albums and their media after sign-in. Owner drafts and controls should be unavailable to that viewer.
- Verify ingest first with synthetic photos over HTTPS and a separate device credential. Once the custom domain is verified, configure the Freenove for it using an approved CA chain and test before relying on it on a walk. Keep credentials and data exports in private storage outside Git.
- Before importing private media, download an owner backup and exercise a restore on the Mac. Keep the archive in private storage outside Git.
- Run `python server/manage.py check --deploy` in the hosted environment. HSTS is scoped to the gallery hostname. Login throttling uses account names so shared reverse-proxy addresses do not lock out unrelated accounts.

### Back up and verify a restore

Open **Backups** as the owner on `pixelcam.myhill.net` and select **Download backup**. The unencrypted tar contains a consistent SQLite snapshot, original photos and telemetry referenced by that snapshot, and the owner binding. It includes private viewer contact details. Active web sessions and the server's environment credentials are excluded. Store the archive in private or encrypted storage.

On the Mac, restore into a new directory and open it on a separate loopback port. Run only the local gallery for the restore check.

```sh
./tools/gallery restore_backup ~/Downloads/pixelcam-backup-YYYYMMDD-HHMMSSZ.tar data/restored-gallery
PIXELCAM_DATA_DIR=data/restored-gallery ./tools/gallery migrate
PIXELCAM_DATA_DIR=data/restored-gallery ./tools/gallery runserver 127.0.0.1:8010 --noreload
```

Sign in at `http://127.0.0.1:8010/` with the same account credentials and check a draft, a published album, and its media. The restore validates database and file integrity before making the database available and requires a new directory. Render credentials and production data stay in place.

### Configure the Freenove for hosted sync

Give the board a separate hosted device credential. Store it on the Mac as `data/hosted-device/freenove.token`. The server stores only the credential digest. Prepare a PEM of trusted root certificates that verifies `pixelcam.myhill.net`, and save it as `data/hosted-device/render-roots.pem`. Render can renew its leaf certificate, so use the trusted roots for its issuers. [Render TLS](https://render.com/docs/tls) · [Mozilla CA roots](https://curl.se/docs/caextract.html)

```sh
.venv/bin/python tools/configure-sync --origin https://pixelcam.myhill.net \
  --ca-file data/hosted-device/render-roots.pem \
  --token-file data/hosted-device/freenove.token --reuse-wifi
./tools/arduino build
```

Omit `--reuse-wifi` to enter Wi-Fi credentials privately in Terminal. After flashing the verified board, replay the simulated walk with `--auto-sync` to check upload into an owner-visible draft. The original photos and telemetry remain on microSD.

### Enable Pixel Post texts

1. Create a Textbelt key, add credits, and request URL approval for `pixelcam.myhill.net`. Describe the use case as a private family gallery that sends draft review links to the owner and published album links to opted-in viewers. [Textbelt credits](https://textbelt.com/purchase/) · [URL approval](https://textbelt.com/whitelist/)
2. Enter `PIXELCAM_TEXTBELT_KEY` and `PIXELCAM_OWNER_REVIEW_PHONE` in Render's Environment settings. The owner phone is an opted-in, verified number in international format. Run `python server/manage.py check_pixel_post_sms` in the Render Shell after saving the variables. The command uses Textbelt test mode and reports the credit balance without sending a text. After URL approval, enable `PIXELCAM_TEXTBELT_ENABLED=1` for an approved live test. Store the key and phone only in Render.
3. Confirm each opted-in viewer's number with them. Open **Menu → Manage viewers** and choose **Verify number** on their account. Editing the phone or disabling texts clears verification. Viewers who selected the previous MMS option can opt into SMS under **Delivery preferences**.
4. Upload a new synthetic album and confirm the owner receives the draft link. Publish it with a verified test viewer and confirm they receive the album link. Check **Preview Pixel Post** for the provider status. Textbelt handles replies of STOP and START. [Textbelt opt-out](https://docs.textbelt.com/compliance)

The worker sends up to 20 texts per UTC day and spaces attempts at least one second apart. Texts that might have been accepted before an interrupted request are marked uncertain. Old previews stay in the outbox as previews.

### Verify the Pixel Post email sender

Use **PixelCam <pixelcam@post.myhill.net>** for Pixel Post. The dedicated sending subdomain keeps its DNS separate from the Google Workspace records at `myhill.net`.

1. Sign in to [Resend](https://resend.com/domains) and add `post.myhill.net`. Enable **Sending** and leave receiving and open and click tracking off. The sender address is available after the subdomain verifies. [Resend domain verification](https://resend.com/docs/dashboard/domains/introduction)
2. In Porkbun, open DNS for `myhill.net` and add the exact sending records shown by Resend, including the DKIM TXT and the SPF TXT and bounce MX at the specified sending host. In **Host**, enter the relative name. For example, enter `resend._domainkey.post` if Resend shows `resend._domainkey.post.myhill.net`. Keep the root DNS records in place. Back in Resend, select **Verify** and wait for sending to show **Verified**. [Porkbun DNS](https://kb.porkbun.com/article/231-how-to-add-dns-records-on-porkbun)
3. Create a **Sending access** API key restricted to `post.myhill.net`. In Render's PixelCam environment, save it as `PIXELCAM_RESEND_API_KEY` and set `PIXELCAM_EMAIL_FROM=pixelcam@post.myhill.net`. Leave `PIXELCAM_EMAIL_ENABLED=0`. [Resend API key permissions](https://resend.com/docs/dashboard/api-keys/permissions)
4. In Render Shell, run `python server/manage.py send_pixel_post_test_email` to check the local settings. For an authorized inbox test, run `python server/manage.py send_pixel_post_test_email --to YOUR_TEST_ADDRESS --send`. It sends one message with a synthetic inline image and a gallery sign-in link while automatic emails are off. Check that it arrives, that the sender and inline image display correctly, and that the link opens PixelCam.
5. In PixelCam's **Manage viewers**, confirm each opted-in viewer's address before selecting **Verify email**. Set `PIXELCAM_EMAIL_ENABLED=1` in Render only after the inbox test and approval to start automatic delivery. New publications can queue individual emails to verified addresses. Each email has a sign-in link, an unsubscribe link, and a resized cover photo when available. The attached copy can be saved or forwarded. Unsubscribing or editing the address cancels pending email for that subscription.

Automatic email is capped at 20 attempts per UTC day. The outbox marks uncertain submissions for review. Accepted messages are recorded as accepted by Resend. Use the provider dashboard and the recipient inbox to confirm delivery.
