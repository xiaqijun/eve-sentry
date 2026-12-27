import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const origin = new URL(process.env.DOWNLOAD_SITE_URL ?? "https://evesentrydownload.kisectool.com").origin;
const read = (file) => readFileSync(new URL("../out/" + file, import.meta.url), "utf8");
const paths = ["/", "/docs", "/docs/client", "/docs/server", "/docs/alerts"];
const pages = new Map(paths.map((path) => {
  const html = read(path === "/" ? "index.html" : path.slice(1) + ".html");
  const data = JSON.parse(html.match(/<script type="application\/ld\+json">(.+?)<\/script>/s)[1]);
  return [path, { html: html.replace(/<script\b[^>]*>.*?<\/script>/gs, ""), data }];
}));

test("sitemap, canonical URLs and crawlable HTML agree", () => {
  assert.ok(read("robots.txt").includes("Sitemap: " + origin + "/sitemap.xml"));
  const locations = [...read("sitemap.xml").matchAll(/<loc>(.*?)<\/loc>/g)].map((m) => m[1]);
  assert.deepEqual(locations.sort(), paths.map((path) => origin + path).sort());
  const titles = new Set();
  const descriptions = new Set();
  for (const [path, { html, data }] of pages) {
    const title = html.match(/<title>([^<]+)<\/title>/)?.[1];
    const description = html.match(/<meta name="description" content="([^"]+)"/)?.[1];
    assert.ok(title?.includes("EVE Sentry") && description, path);
    titles.add(title);
    descriptions.add(description);
    assert.equal(html.match(/<h1\b/g)?.length, 1, path);
    assert.match(html, /<meta name="robots" content="index, follow/);
    const canonical = html.match(/<link rel="canonical" href="([^"]+)"/)?.[1];
    assert.equal(new URL(canonical).href, origin + path);
    if (path !== "/") assert.equal(data.breadcrumb.itemListElement.at(-1).item, origin + path);
    assert.doesNotMatch(html, /&lt;a id=/);
  }
  assert.equal(titles.size, pages.size);
  assert.equal(descriptions.size, pages.size);
});

test("the Windows download is identified and the FAQ matches visible answers", () => {
  const home = pages.get("/");
  const app = home.data["@graph"].find((item) => item["@type"] === "SoftwareApplication");
  assert.equal(app.downloadUrl, origin + "/download/latest");
  assert.equal(app.offers.price, 0);
  assert.ok(home.html.includes('href="' + app.downloadUrl + '"'));
  assert.ok(home.html.includes("免费下载"));
  const docs = pages.get("/docs");
  assert.equal(docs.data.mainEntity.length, docs.html.match(/<dt\b/g)?.length);
  for (const item of docs.data.mainEntity) {
    assert.ok(docs.html.includes(item.name) && docs.html.includes(item.acceptedAnswer.text));
    assert.ok(docs.html.includes('id="' + new URL(item.url).hash.slice(1) + '"'));
  }
});

test("the troubleshooting guide is reachable from the manuals without JavaScript", () => {
  const guide = pages.get("/docs/alerts");
  for (const path of ["/docs", "/docs/client", "/docs/server"]) {
    const links = [...pages.get(path).html.matchAll(/<a\b[^>]* href="([^"]+)"/g)];
    assert.ok(links.some(([, href]) => {
      const link = new URL(href, origin + path);
      return link.origin === origin && link.pathname === "/docs/alerts" && link.hash;
    }), path);
  }
  const sections = [...guide.html.matchAll(/<h2 id="([^"]+)"/g)].map((match) => match[1]);
  const targets = [...guide.html.matchAll(/<a\b[^>]* href="([^"]+)"/g)]
    .map(([, href]) => new URL(href, origin + "/docs/alerts"))
    .filter((link) => link.origin === origin && link.pathname === "/docs/alerts")
    .map((link) => decodeURIComponent(link.hash.slice(1)));
  assert.ok(sections.length >= 4);
  for (const id of sections) assert.ok(targets.includes(id), id);
  assert.ok(guide.html.includes('aria-current="page"'));
  assert.equal(guide.data.breadcrumb.itemListElement.at(-1).name, "预警排查");
});

test("internal links point to existing sections in the exported guides", () => {
  for (const [path, { html }] of pages) {
    for (const [, href] of html.matchAll(/<a\b[^>]* href="([^"]+)"/g)) {
      const url = new URL(href, origin + path);
      if (url.origin !== origin || !url.hash) continue;
      const id = decodeURIComponent(url.hash.slice(1));
      assert.ok(pages.get(url.pathname)?.html.includes('id="' + id + '"'), href);
    }
  }
});
