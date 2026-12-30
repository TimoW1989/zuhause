// Quellen und Tutor laufen neben der Lektion mit. Sind sie höher als der Bildschirm, bleiben sie erst
// stehen, wenn ihr Ende zu sehen ist. Ohne JavaScript ist es am Ende der Lektion zu sehen.
(() => {
  const neben = document.getElementById("neben");
  if (!neben) return;
  new ResizeObserver(() => {
    neben.style.setProperty("--hoch", `${neben.offsetHeight}px`);
  }).observe(neben);
})();
