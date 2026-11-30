import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const destination = fileURLToPath(new URL("../src/components/ui/seat/", import.meta.url));
const manifest = join(destination, "source.json");
const upstream = "https://github.com/xiaqijun/GloryNavy_Seat";
const normalize = (content) => content.toString().replaceAll("\r\n", "\n");
const checksum = (content) => createHash("sha256").update(normalize(content)).digest("hex");
const files = {
  "web/src/components/ui/button.tsx": "button.tsx",
  "web/src/components/ui/card.tsx": "card.tsx",
  "web/src/components/ui/dialog.css": "dialog.css",
  "web/src/components/ui/icon-action.tsx": "icon-action.tsx",
  "web/src/components/ui/select.tsx": "select.tsx",
  "web/src/components/ui/select.css": "select.css",
  "web/src/components/ui/toast.tsx": "toast.tsx",
  "web/src/components/ui/toast-context.ts": "toast-context.ts",
  "web/src/components/ui/toast.css": "toast.css",
  "web/src/components/search-input.tsx": "search-input.tsx",
  "web/src/components/search-input.css": "search-input.css",
  "web/src/theme.css": "theme.css",
};
const sharedControls = {
  "web/src/components/ui/action-menu.tsx": "action-menu.tsx",
  "web/src/components/ui/controls.css": "controls.css",
  "web/src/components/ui/data.tsx": "data.tsx",
  "web/src/components/ui/dialog.tsx": "dialog.tsx",
  "web/src/components/ui/drawer.tsx": "drawer.tsx",
  "web/src/components/ui/form-dialog.tsx": "form-dialog.tsx",
  "web/src/components/ui/forms.tsx": "forms.tsx",
  "web/src/components/ui/presentation.tsx": "presentation.tsx",
  "web/src/components/ui/tabs.tsx": "tabs.tsx",
  "web/src/components/ui/theme-select.tsx": "theme-select.tsx",
  "web/src/components/ui/workspace.css": "workspace.css",
  "web/src/components/ui/workspace.tsx": "workspace.tsx",
};
const mapping = { ...files, ...sharedControls };

function checkSnapshot() {
  const snapshot = JSON.parse(readFileSync(manifest, "utf8"));
  if (snapshot.upstream !== upstream || !/^[a-f0-9]{40}$/.test(snapshot.revision) ||
    Object.keys(snapshot.files ?? {}).length !== Object.keys(mapping).length) {
    throw new Error("Invalid SeAT source manifest");
  }
  for (const [source, name] of Object.entries(mapping)) {
    if (checksum(readFileSync(join(destination, name))) !== snapshot.files[source]) {
      throw new Error(`SeAT snapshot differs: ${name}`);
    }
  }
  console.log(`${Object.keys(mapping).length} SeAT source files verified from the local snapshot`);
}

function syncSources(checkout, requestedRevision, flags) {
  const git = (...args) => execFileSync("git", ["-C", checkout, ...args]);
  const revision = git("rev-parse", "--verify", "--end-of-options", `${requestedRevision}^{commit}`).toString().trim();
  const workingControls = flags.includes("--working-controls");
  const sources = Object.entries(mapping).map(([source, name]) => ({
    source,
    path: join(destination, name),
    content: workingControls && Object.hasOwn(sharedControls, source)
      ? readFileSync(join(checkout, source))
      : git("show", `${revision}:${source}`),
  }));
  const provenance = {
    upstream,
    revision,
    source: workingControls ? "working-controls" : "commit",
    files: Object.fromEntries(sources.map(({ source, content }) => [source, checksum(content)])),
  };
  const record = `${JSON.stringify(provenance, null, 2)}\n`;

  if (flags.includes("--check")) {
    checkSnapshot();
    if (normalize(readFileSync(manifest)) !== record) throw new Error("SeAT upstream files differ from the snapshot");
  } else {
    mkdirSync(destination, { recursive: true });
    for (const { path, content } of sources) writeFileSync(path, content);
    writeFileSync(manifest, record);
  }
  console.log(`${sources.length} SeAT source files matched against ${revision}${workingControls ? " and the SeAT working controls" : ""}`);
}

const args = process.argv.slice(2);
if (args.length === 1 && args[0] === "--check") {
  checkSnapshot();
} else {
  const [checkout, revision, ...flags] = args;
  if (!checkout || !revision || flags.some((flag) => !["--check", "--working-controls"].includes(flag))) {
    throw new Error("Usage: node tooling/sync-seat-ui.mjs --check | <SeAT checkout> <revision> [--check] [--working-controls]");
  }
  syncSources(checkout, revision, flags);
}
