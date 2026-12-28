"use strict";

const popovers = document.querySelectorAll("[data-site-popover]");

document.addEventListener("click", (event) => {
  for (const popover of popovers) {
    if (popover.open && !popover.contains(event.target)) popover.open = false;
  }
});

for (const popover of popovers) {
  popover.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !popover.open) return;
    event.preventDefault();
    popover.open = false;
    popover.querySelector("summary").focus();
  });
}

const albumShare = document.querySelector("[data-album-share]");
if (albumShare) {
  const url = albumShare.querySelector("input");
  const status = albumShare.querySelector("[role=status]");
  const copy = albumShare.querySelector("[data-copy-album]");
  const share = albumShare.querySelector("[data-native-share]");

  copy.hidden = false;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(url.value);
      status.textContent = "Link copied. Viewers need to sign in.";
    } catch {
      url.focus();
      url.select();
      status.textContent = "Link selected. Copy it to share.";
    }
  });

  if (typeof navigator.share === "function") {
    share.hidden = false;
    share.addEventListener("click", async () => {
      try {
        await navigator.share({title: document.querySelector("h1").textContent, url: url.value});
      } catch (error) {
        if (error.name !== "AbortError") status.textContent = "Use Copy link to share this album.";
      }
    });
  }
}
