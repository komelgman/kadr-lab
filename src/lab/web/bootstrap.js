"use strict";
(async () => {
  try {
    if (!token) throw new Error("Откройте лабораторию через ярлык «Кадр — лаборатория».");
    showSettings(await api("settings"));
    await poll();
  } catch (error) {alertMessage(error.message);}
})();
