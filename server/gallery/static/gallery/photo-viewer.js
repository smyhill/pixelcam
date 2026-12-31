"use strict";

const photoViewer = document.getElementById("photo-viewer");

if (typeof photoViewer?.showModal === "function") {
  const gallery = document.querySelector("[data-photo-gallery]");
  const photoCount = document.getElementById("album-photo-count");
  const stage = photoViewer.querySelector(".photo-viewer-stage");
  const track = stage.querySelector(".photo-viewer-track");
  const position = photoViewer.querySelector(".photo-viewer-position");
  const info = photoViewer.querySelector(".photo-viewer-info");
  const infoToggle = photoViewer.querySelector("[data-info-toggle]");
  const previous = photoViewer.querySelector("[data-prev]");
  const next = photoViewer.querySelector("[data-next]");
  const download = photoViewer.querySelector("[data-download-photo]");
  const reviewControls = photoViewer.querySelector("[data-viewer-review]");
  const favorite = photoViewer.querySelector("[data-viewer-favorite]");
  const visibility = photoViewer.querySelector("[data-viewer-visibility]");
  const cover = photoViewer.querySelector("[data-viewer-cover]");
  const errorMessage = photoViewer.querySelector(".photo-viewer-error");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const photoLinks = () => Array.from(gallery.querySelectorAll(".photo-open"));
  const reviewForm = (link) => link.parentElement.querySelector("[data-photo-review]");
  let links = photoLinks();
  let index = 0;
  let openerUrl;
  let gesture;
  let animation;
  let saving = false;

  function updateControls() {
    const locked = Boolean(animation) || saving;
    previous.setAttribute("aria-disabled", String(locked || index === 0));
    next.setAttribute("aria-disabled", String(locked || index === links.length - 1));
    if (favorite) {
      favorite.setAttribute("aria-disabled", String(locked));
      visibility.setAttribute("aria-disabled", String(locked));
      cover.setAttribute("aria-disabled", String(locked || links[index]?.hasAttribute("data-cover-photo") === true));
    }
  }

  function renderPhoto(target) {
    index = target;
    Array.from(track.children).forEach((image, slot) => {
      const link = links[index + slot - 1];
      image.setAttribute("aria-hidden", String(slot !== 1));
      image.alt = slot === 1 ? link.querySelector("img").alt : "";
      if (!link) image.removeAttribute("src");
      else if (image.src !== link.href) image.src = link.href;
    });
    const link = links[index];
    download.href = link.dataset.download;
    const hidden = link.hasAttribute("data-hidden") ? " · Hidden from viewers" : "";
    const burst = link.closest("[data-photo-burst]")?.dataset.photoBurst;
    const burstLabel = burst ? `Burst ${burst} · ` : "";
    position.textContent = `${burstLabel}Photo ${index + 1} of ${links.length} · ${link.dataset.offset}${hidden}`;
    if (!info.hidden) renderInfo();
    if (favorite) {
      const form = reviewForm(link);
      const hideButton = form?.querySelector("[data-visibility]");
      reviewControls.hidden = !hideButton;
      if (hideButton) {
        favorite.value = form.querySelector("[data-favorite]").value;
        const starred = favorite.value === "unfavorite";
        favorite.setAttribute("aria-pressed", String(starred));
        favorite.querySelector("[data-star]").textContent = starred ? "★" : "☆";
        visibility.value = hideButton.value;
        visibility.textContent = hideButton.value === "show" ? "Restore photo" : "Hide photo";
        cover.hidden = link.hasAttribute("data-hidden");
        cover.textContent = link.hasAttribute("data-cover-photo") ? "Cover photo" : "Set as cover";
      }
    }
    updateControls();
  }

  function renderInfo() {
    const details = links[index].parentElement.querySelector(".photo-details-source");
    if (info.contains(document.activeElement)) infoToggle.focus({preventScroll: true});
    info.replaceChildren(details.content.cloneNode(true));
    info.scrollTop = 0;
  }

  function transformAt(offset) {
    return `translateX(${offset - stage.clientWidth}px)`;
  }

  function slideTo(target, drag = 0) {
    if (animation || saving) return;
    if (target < 0 || target >= links.length) target = index;
    const direction = Math.sign(target - index);
    const finish = () => {
      if (direction > 0) track.append(track.firstElementChild);
      if (direction < 0) track.prepend(track.lastElementChild);
      track.style.removeProperty("transform");
      renderPhoto(target);
    };
    if (reducedMotion.matches || typeof track.animate !== "function" || (!direction && !drag)) {
      finish();
      return;
    }
    const transition = track.animate([
      {transform: transformAt(drag)},
      {transform: transformAt(-direction * stage.clientWidth)},
    ], {duration: 240, easing: "cubic-bezier(.2, .7, .3, 1)", fill: "forwards"});
    animation = transition;
    updateControls();
    transition.onfinish = () => {
      animation = undefined;
      finish();
      transition.cancel();
    };
  }

  async function reviewPhoto(button) {
    if (gesture || button.getAttribute("aria-disabled") === "true") return;
    const reviewed = links[index];
    const form = reviewForm(reviewed);
    if (!form) return;
    const body = new FormData(form);
    if (!body.has("view")) body.set("view", "viewer");
    body.set("action", button.value);
    saving = true;
    errorMessage.hidden = true;
    updateControls();
    try {
      const response = await fetch(form.getAttribute("action"), {
        method: "POST", body, headers: {Accept: "application/json"},
      });
      if (!response.ok) throw new Error("Review could not be saved");
      const result = await response.json();
      const currentUrl = links[index].href;
      if (result.tile) {
        const replacement = document.createElement("template");
        replacement.innerHTML = result.tile;
        reviewed.parentElement.replaceWith(replacement.content.firstElementChild);
        for (const link of gallery.querySelectorAll(`[data-album-id="${reviewed.dataset.albumId}"]`)) {
          link.toggleAttribute("data-cover-photo", link.getAttribute("href") === result.cover_url);
        }
      } else {
        gallery.innerHTML = result.photos;
        photoCount.innerHTML = result.count;
      }
      links = photoLinks();
      const current = links.findIndex((link) => link.href === currentUrl);
      index = current >= 0 ? current : Math.max(0, Math.min(index, links.length - 1));
      if (!links.length && photoViewer.open) photoViewer.close();
      else if (photoViewer.open) renderPhoto(index);
    } catch {
      errorMessage.textContent = "Couldn’t save this change. Try again.";
      errorMessage.hidden = false;
    } finally {
      saving = false;
      updateControls();
    }
  }

  function openPhoto(link) {
    openerUrl = link.href;
    if (errorMessage && !saving) errorMessage.hidden = true;
    renderPhoto(links.indexOf(link));
    photoViewer.showModal();
  }

  gallery.addEventListener("click", (event) => {
    const link = event.target.closest(".photo-open");
    if (!link || event.defaultPrevented || event.button !== 0 ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    openPhoto(link);
  });

  if (favorite) {
    favorite.addEventListener("click", () => reviewPhoto(favorite));
    visibility.addEventListener("click", () => reviewPhoto(visibility));
    cover.addEventListener("click", () => reviewPhoto(cover));
  }
  previous.addEventListener("click", () => slideTo(index - 1));
  next.addEventListener("click", () => slideTo(index + 1));
  infoToggle.addEventListener("click", () => {
    info.hidden = !info.hidden;
    infoToggle.setAttribute("aria-expanded", String(!info.hidden));
    if (info.hidden) info.replaceChildren();
    else renderInfo();
  });
  photoViewer.querySelector("[data-close]").addEventListener("click", () => photoViewer.close());
  photoViewer.addEventListener("close", () => {
    gesture = undefined;
    animation?.cancel();
    animation = undefined;
    track.style.removeProperty("transform");
    for (const image of track.children) image.removeAttribute("src");
    info.replaceChildren();
    const returnLink = links.find((link) => link.href === openerUrl) ?? links[index] ?? gallery;
    returnLink.focus({preventScroll: true});
  });
  photoViewer.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      slideTo(index + (event.key === "ArrowLeft" ? -1 : 1));
    }
  });

  stage.addEventListener("pointerdown", (event) => {
    if (animation || saving || !event.isPrimary || event.button !== 0) return;
    gesture = {id: event.pointerId, x: event.clientX, y: event.clientY, offset: 0};
    stage.setPointerCapture(event.pointerId);
  });
  stage.addEventListener("pointermove", (event) => {
    if (gesture?.id !== event.pointerId) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    const atEdge = (dx > 0 && index === 0) || (dx < 0 && index === links.length - 1);
    gesture.offset = Math.abs(dx) > Math.abs(dy) ? (atEdge ? dx / 4 : dx) : 0;
    track.style.transform = transformAt(gesture.offset);
  });
  stage.addEventListener("pointercancel", (event) => {
    if (gesture?.id !== event.pointerId) return;
    const {offset} = gesture;
    gesture = undefined;
    slideTo(index, offset);
  });
  stage.addEventListener("pointerup", (event) => {
    if (gesture?.id !== event.pointerId) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    const {offset} = gesture;
    gesture = undefined;
    const swiped = Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy) * 1.4;
    slideTo(swiped ? index - Math.sign(dx) : index, offset);
  });

  const slideshow = document.querySelector("[data-slideshow]");
  if (slideshow) {
    const play = photoViewer.querySelector("[data-play]");
    let timer;
    function pause() {
      clearInterval(timer);
      timer = undefined;
      play.textContent = "Play";
    }
    function start() {
      pause();
      play.textContent = "Pause";
      timer = setInterval(() => {
        if (!photoViewer.open || document.hidden) return pause();
        if (index === links.length - 1) renderPhoto(0);
        else slideTo(index + 1);
      }, 5000);
    }
    slideshow.hidden = false;
    slideshow.addEventListener("click", () => {
      openPhoto(links[0]);
      start();
    });
    play.addEventListener("click", () => timer ? pause() : start());
    for (const button of [previous, next, infoToggle]) button.addEventListener("click", pause);
    stage.addEventListener("pointerdown", pause);
    photoViewer.addEventListener("keydown", event => {
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") pause();
    });
    photoViewer.addEventListener("close", pause);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) pause();
    });
  }

  if (photoViewer.dataset.openPhoto) {
    const link = links.find((photo) => photo.parentElement.id === photoViewer.dataset.openPhoto);
    if (link) openPhoto(link);
  } else if (photoViewer.hasAttribute("data-open-on-load")) {
    openPhoto(links.find((link) => !link.hasAttribute("data-hidden")) ?? links[0]);
  }
}
