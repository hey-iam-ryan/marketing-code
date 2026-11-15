"use strict";

const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const embeddedPrefix = Buffer.from("window.__VIDEO_FACTORY_LOTTIE_DATA__ = ", "utf8");
const kitDirectory = __dirname;
const assetPath = "kit/animations/mood-sparkle.json";
const animationPath = path.join(kitDirectory, "animations", "mood-sparkle.json");
const runnerPath = path.join(kitDirectory, "lottie-runner.js");
const outputPath = path.join(kitDirectory, ".lottie-runner.js.tmp");
const manifestPath = path.join(kitDirectory, "asset-manifest.json");

// Manifests record the checked-in source, not the build output. Stripping the injected
// prefix keeps the checksum meaningful and makes this script safe to run twice.
function sourceBytes(bytes) {
  if (!bytes.subarray(0, embeddedPrefix.length).equals(embeddedPrefix)) return bytes;
  const newline = bytes.indexOf(0x0a);
  return newline === -1 ? Buffer.alloc(0) : bytes.subarray(newline + 1);
}

const animation = JSON.parse(fs.readFileSync(animationPath, "utf8"));
const runner = sourceBytes(fs.readFileSync(runnerPath)).toString("utf8");
const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
if (animation.layers.length !== 1 || animation.layers[0].shapes.length !== 1) {
  throw new Error("The bundled Lottie runner supports one shape layer only");
}
if (manifest.version !== 1 || !Array.isArray(manifest.assets)) {
  throw new Error("The kit asset manifest has an unsupported version");
}

manifest.assets.forEach((asset) => {
  if (!asset.path.startsWith("kit/") || !asset.source_sha256) {
    throw new Error("The kit asset manifest has an invalid source record");
  }
  const sourcePath = path.join(kitDirectory, asset.path.slice("kit/".length));
  const sourceHash = crypto
    .createHash("sha256")
    .update(sourceBytes(fs.readFileSync(sourcePath)))
    .digest("hex");
  if (sourceHash !== asset.source_sha256) {
    throw new Error(`The kit asset checksum does not match ${asset.path}`);
  }
});

const payload = JSON.stringify({ [assetPath]: animation });
fs.writeFileSync(
  outputPath,
  `${embeddedPrefix.toString("utf8")}${payload};\n${runner}`,
  "utf8"
);
fs.renameSync(outputPath, runnerPath);
