"use strict";

const photoViewer = document.getElementById("photo-viewer");

if (typeof photoViewer?.showModal === "function") {
  const links = Array.from(document.querySelectorAll(".photo-open"));
  const stage = photoViewer.querySelector(".photo-viewer-stage");
  const image = stage.querySelector("img");
  const position = photoViewer.querySelector(".photo-viewer-position");
  const previous = photoViewer.querySelector("[data-prev]");
  const next = photoViewer.querySelector("[data-next]");
  const download = photoViewer.querySelector("[data-download-photo]");
  let index = 0;
  let opener;
  let gesture;

  function showPhoto(target) {
    if (target < 0 || target >= links.length) return;
    index = target;
    const link = links[index];
    image.alt = link.querySelector("img").alt;
    image.src = link.href;
    download.href = link.dataset.download;
    const hidden = link.hasAttribute("data-hidden") ? " · Hidden from viewers" : "";
    position.textContent = `Photo ${index + 1} of ${links.length} · ${link.dataset.offset}${hidden}`;
    previous.setAttribute("aria-disabled", String(index === 0));
    next.setAttribute("aria-disabled", String(index === links.length - 1));
  }

  links.forEach((link, start) => {
    link.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button !== 0 ||
          event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      opener = link;
      showPhoto(start);
      photoViewer.showModal();
    });
  });

  previous.addEventListener("click", () => showPhoto(index - 1));
  next.addEventListener("click", () => showPhoto(index + 1));
  photoViewer.querySelector("[data-close]").addEventListener("click", () => photoViewer.close());
  photoViewer.addEventListener("close", () => {
    gesture = undefined;
    image.removeAttribute("src");
    opener?.focus({preventScroll: true});
  });
  photoViewer.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      showPhoto(index + (event.key === "ArrowLeft" ? -1 : 1));
    }
  });

  stage.addEventListener("pointerdown", (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    gesture = {id: event.pointerId, x: event.clientX, y: event.clientY};
    stage.setPointerCapture(event.pointerId);
  });
  stage.addEventListener("pointercancel", (event) => {
    if (gesture?.id === event.pointerId) gesture = undefined;
  });
  stage.addEventListener("pointerup", (event) => {
    if (gesture?.id !== event.pointerId) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    gesture = undefined;
    if (Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy) * 1.4) {
      showPhoto(index + (dx < 0 ? 1 : -1));
    }
  });
}
