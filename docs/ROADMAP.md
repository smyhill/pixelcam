# PixelCam feature roadmap

The next software work can use simulated walks and test accounts while the Polar H10 and live Textbelt delivery are pending.

## 1. Faster draft review (implemented)

Group photos by capture event so the owner can compare the frames from one burst. Add **Set as cover** to the draft swipe viewer alongside Favorite, Hide, and Restore. Keep all frames available in the draft until the owner makes a choice.

Start with a multi-burst test album on a phone-sized screen. A review should preserve the current photo, update the cover immediately, and allow the owner to restore a hidden frame. Verify the shared album contains only the visible frames and displays the chosen cover.

## 2. Heart-rate timeline and sharing (implemented)

Link each burst in the album's heart-rate chart to its photos. Label simulated readings and signal gaps, and show the clock used for each trace. Use event IDs and recorded timing metadata to associate bursts and photos across the simulated and recorded cases.

Give the owner a separate album-level control for sharing the chart and CSV. Make the choice visible at publication, preserve each existing published album's current access, and test both the chart and direct CSV URL with a viewer account.

## 3. Pixel Post delivery history (implemented)

Add one owner page for recent review alerts and viewer notifications. Show the album, channel, and status, including dry-run results and uncertain delivery. Any retry should follow the existing eligibility rules so it cannot replay a send that may already have been accepted. Use the dry-run worker to verify the page and its access controls.

## 4. Offline capture dates (board clock verified)

Recover walk and photo times from the home Wi-Fi clock when the Freenove has kept the same boot. Reuse the resolved timestamp on retry. If no reliable capture time is available, show the labeled import date. The Freenove recovered and synced the walk start. The full photo transfer still needs physical verification after clock and HTTPS timeouts during the isolated bench test.

## 5. Walk titles and capture-month browsing (implemented)

Suggest editable names from the capture day and time in the journal time zone. Let signed-in viewers filter the albums they can already see by capture month.

## 6. Draft cover suggestions (implemented)

Rank visible photos by sharpness and exposure when the owner asks for a suggestion. Open the candidate in the swipe viewer and let the owner approve it explicitly.

## 7. Walk notes (implemented)

Let the owner add, edit, or clear a short note while reviewing a draft. Signed-in viewers see the saved note on the album page after publication.

## Validation when the dependencies arrive

- **Polar H10.** Start with the short bench check. Once signal quality is established, collect a supervised walk, annotate observable activities, and use the local replay report to compare missed or extra bursts before adjusting the camera's sensitivity.
- **Textbelt.** After URL approval, verify one owner text to a private draft followed by one published-album text to a verified, opted-in test viewer. Check receipt and sign-in on the phone.
