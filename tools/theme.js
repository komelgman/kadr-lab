(() => {
  const key = "kadr.docs.theme";
  const root = document.documentElement;
  const themes = ["light", "dark"];
  try {
    const saved = localStorage.getItem(key);
    if (themes.includes(saved)) root.dataset.theme = saved;
  } catch {
    // The page also works with browser storage disabled.
  }

  document.addEventListener("DOMContentLoaded", () => {
    const selector = document.getElementById("theme");
    selector.value = root.dataset.theme || "system";
    selector.hidden = false;
    selector.addEventListener("change", () => {
      const value = selector.value;
      if (themes.includes(value)) root.dataset.theme = value;
      else delete root.dataset.theme;
      try {
        if (root.dataset.theme) localStorage.setItem(key, value);
        else localStorage.removeItem(key);
      } catch {
        // Keep the current page's selection in memory.
      }
    });
  });
})();
