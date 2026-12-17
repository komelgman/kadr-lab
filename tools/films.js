function showPlayer(video) {
  const screen = video.parentElement;
  screen.querySelector("button").hidden = true;
  screen.querySelector("time").hidden = true;
  video.controls = true;
}

function showPoster(video) {
  const screen = video.parentElement;
  video.controls = false;
  screen.querySelector("button").hidden = false;
  screen.querySelector("time").hidden = false;
}

for (const video of document.querySelectorAll(".screen video")) {
  showPoster(video);
  video.parentElement.querySelector("button").addEventListener("click", () => {
    showPlayer(video);
    video.focus();
    video.play().catch(() => { /* Native controls let the viewer retry. */ });
  });
  video.addEventListener("play", () => {
    if (video.paused) return;
    showPlayer(video);
    for (const other of document.querySelectorAll(".screen video")) {
      if (other !== video) other.pause();
    }
  });
  video.addEventListener("ended", () => showPoster(video));
}

// Paired cuts have the same soundtrack and timing in both designs.
const picker = document.querySelector(".design-picker");
const panels = document.querySelectorAll(".films");
let active = document.querySelector(".films[data-design=otus]");
picker.querySelector("[value=otus]").checked = true;

picker.addEventListener("change", (event) => {
  const next = Array.from(panels).find(panel => panel.dataset.design === event.target.value);
  if (!next || next === active) return;
  const targets = next.querySelectorAll("video");
  active.querySelectorAll("video").forEach((video, index) => {
    const target = targets[index];
    const playing = !video.paused && !video.ended;
    const time = video.ended ? 0 : video.currentTime;
    video.pause();
    target.volume = video.volume;
    target.muted = video.muted;
    target.defaultPlaybackRate = target.playbackRate = video.playbackRate;
    if (playing || time || video.controls) {
      showPlayer(target);
      target.preload = "auto";
      target.currentTime = time;
      if (playing) target.play().catch(() => { /* Native controls remain available. */ });
    } else if (target.controls) {
      target.load();
      showPoster(target);
    }
  });
  active = next;
});
