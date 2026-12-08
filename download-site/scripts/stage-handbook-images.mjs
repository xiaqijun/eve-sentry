import { copyFile, mkdir } from "node:fs/promises";

const source = new URL("../../docs/images/", import.meta.url);
const target = new URL("../public/docs/images/", import.meta.url);
const handbookImages = [
  "windows-connection.png",
  "windows-alert-overlay.png",
  "web-starmap.png",
  "qq-hostile-notice-preview.png",
];

await mkdir(target, { recursive: true });
await Promise.all(handbookImages.map((name) => copyFile(
  new URL(name, source),
  new URL(name, target)
)));
