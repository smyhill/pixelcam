# PixelCam feature roadmap

Software tests can use simulated walks and synthetic accounts while the Polar H10 is pending.

## 1. Faster draft review (implemented)

Group photos by capture event so the owner can compare the frames from one burst. Add **Set as cover** to the draft swipe viewer alongside Favorite, Hide, and Restore. Keep all frames available in the draft until the owner makes a choice.

Start with a multi-burst test album on a phone-sized screen. A review should preserve the current photo, update the cover immediately, and allow the owner to restore a hidden frame. Verify the shared album contains only the visible frames and displays the chosen cover.

## 2. Heart-rate timeline and sharing (implemented)

Link each burst in the album's heart-rate chart to its photos. Label simulated readings and signal gaps, and show the clock used for each trace. Use event IDs and recorded timing metadata to associate bursts and photos across the simulated and recorded cases.

Give the owner a separate album-level control for sharing the chart and CSV. Make the choice visible at publication, preserve each existing published album's current access, and test both the chart and direct CSV URL with a viewer account.

## 3. Pixel Post delivery history (implemented)

Add one owner page for recent review alerts and viewer notifications. Show the album, channel, and status, including dry-run results and uncertain delivery. Any retry should follow the existing eligibility rules so it cannot replay a send that may already have been accepted. Use the dry-run worker to verify the page and its access controls.

## 4. Offline capture dates (hardware verified)

Recover walk and photo times from the home Wi-Fi clock when the Freenove has kept the same boot. Reuse the resolved timestamp on retry. If no reliable capture time is available, show the labeled import date. A physical Freenove successfully recovered and uploaded all three photo timestamps and telemetry after failing over to a second time server.

## 5. Walk titles and capture-month browsing (implemented)

Suggest editable names from the capture day and time in the journal time zone. Let signed-in viewers filter the albums they can already see by capture month.

## 6. Draft cover suggestions (implemented)

Rank visible photos by sharpness and exposure when the owner asks for a suggestion. Open the candidate in the swipe viewer and let the owner approve it explicitly.

## 7. Walk notes (implemented)

Let the owner add, edit, or clear a short note while reviewing a draft. Signed-in viewers see the saved note on the album page after publication.

## 8. Upload diagnostics (implemented)

Show the last upload stage that advanced, the last retry reason, and whether the server is waiting for the next attempt. The Freenove includes its latest retry with the next request it can deliver. Sync remains compatible with older firmware, and a disconnected device can only report its retry after it reaches the server again.

## 9. Private test walks (implemented)

Let the owner run the same capture and sync pipeline with a session marked as a private test on microSD. The device requires confirmation from the server before sending files. The album remains owner-only after completion and never queues Pixel Post.

## 10. Publish preview and quiet publishing (implemented)

Show the cover, visible and hidden photo counts, heart-rate sharing controls, and expected Pixel Post recipient counts before publishing. The owner can publish and notify or share the album quietly without queuing email or text.

## Validation when the dependencies arrive

- **Polar H10.** Start with the short bench check. Once signal quality is established, collect a supervised walk, annotate observable activities, and use the local replay report to compare missed or extra bursts before adjusting the camera's sensitivity.
