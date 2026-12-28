"use strict";

const popovers = document.querySelectorAll("[data-site-popover]");

function dismissOutsidePopovers(event) {
  for (const popover of popovers) {
    if (popover.open && !popover.contains(event.target)) popover.open = false;
  }
}

// Touching plain page content can produce a pointer event without a bubbling click.
document.addEventListener("pointerdown", dismissOutsidePopovers, true);
document.addEventListener("click", dismissOutsidePopovers);

for (const popover of popovers) {
  popover.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !popover.open) return;
    event.preventDefault();
    popover.open = false;
    popover.querySelector("summary").focus();
  });
}

const linkShare = document.querySelector("[data-link-share]");
if (linkShare) {
  const url = linkShare.querySelector("input");
  const status = linkShare.querySelector("[role=status]");
  const copy = linkShare.querySelector("[data-copy-link]");
  const share = linkShare.querySelector("[data-native-share]");

  copy.hidden = false;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(url.value);
      status.textContent = copy.dataset.copyMessage;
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
        if (error.name !== "AbortError") status.textContent = "Copy the link to share it from another app.";
      }
    });
  }
}
