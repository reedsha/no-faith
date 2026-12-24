import { copyFileSync, mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const appDir = resolve(here, "..");
const repoRoot = resolve(appDir, "..");
const srcHtml = resolve(appDir, "src", "index.html");
const wwwDir = resolve(appDir, "www");
const dstHtml = resolve(wwwDir, "index.html");

mkdirSync(wwwDir, { recursive: true });
copyFileSync(srcHtml, dstHtml);

const manifestPath = resolve(wwwDir, "manifest.webmanifest");
const manifest = {
  name: "Faith Mini",
  short_name: "Faith Mini",
  start_url: "./index.html",
  display: "standalone",
  background_color: "#0c0c0e",
  theme_color: "#0c0c0e",
};
writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + "\n", "utf8");

console.log(`Synced ${srcHtml} -> ${dstHtml}`);
