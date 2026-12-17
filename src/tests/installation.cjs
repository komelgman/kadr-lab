const path = require("node:path");
module.exports = process.env.KADR_LAB_INSTALL
  ? path.resolve(process.env.KADR_LAB_INSTALL)
  : path.join(process.env.LOCALAPPDATA, "Kadr");
