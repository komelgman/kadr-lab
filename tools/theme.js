(() => {
  const key = "kadr.docs.theme";
  const root = document.documentElement;
  const apply = (value) => {
    if (value === "light" || value === "dark") root.dataset.theme = value;
    else delete root.dataset.theme;
  };
  function restore() {
    try {
      apply(localStorage.getItem(key));
    } catch {
      // Keep the current selection if browser storage is disabled.
    }
  }

  restore();
  document.addEventListener("DOMContentLoaded", () => {
    const selector = document.getElementById("theme");
    selector.value = root.dataset.theme || "system";
    selector.hidden = false;
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) restore();
      selector.value = root.dataset.theme || "system";
    });
    selector.addEventListener("change", () => {
      apply(selector.value);
      try {
        if (root.dataset.theme) localStorage.setItem(key, selector.value);
        else localStorage.removeItem(key);
      } catch {
        // This page can still switch themes without storage.
      }
    });
  });
})();
