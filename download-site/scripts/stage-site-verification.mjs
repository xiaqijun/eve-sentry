import { copyFile, readFile, readdir, writeFile } from "node:fs/promises";

// Never grant the upstream webmaster accounts ownership of a self-hosted site.
const host = "evesentrydownload.kisectool.com";
const origin = new URL(process.env.DOWNLOAD_SITE_URL ?? "https://" + host).origin;
if (process.env.GITHUB_REPOSITORY === "xiaqijun/eve-sentry" && origin === "https://" + host) {
  const source = new URL("../verification/" + host + "/", import.meta.url);
  const output = new URL("../out/", import.meta.url);
  const google = (await readdir(source)).find((name) => /^google[a-f0-9]+\.html$/.test(name));
  if (!google || (await readFile(new URL(google, source), "utf8")).trim() !== "google-site-verification: " + google) {
    throw new Error("Invalid Google Search Console verification file");
  }
  for (const name of [google, "BingSiteAuth.xml"]) {
    await copyFile(new URL(name, source), new URL(name, output));
  }

  // Cloudflare normally redirects .html requests. Serve Google's exact path with HTTP 200.
  await writeFile(new URL("_redirects", output), `/${google} /${google.slice(0, -5)} 200\n`);
}
