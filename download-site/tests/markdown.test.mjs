import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { test } from "node:test";

const origin = new URL(process.env.DOWNLOAD_SITE_URL ?? "https://evesentrydownload.kisectool.com").origin;
const output = new URL("../out/", import.meta.url);
const read = (name) => readFileSync(new URL(name, output), "utf8");
const versions = new Map([
  ["/", "index.md"],
  ["/docs", "docs.md"],
  ["/docs/client", "docs/client.md"],
  ["/docs/server", "docs/server.md"],
  ["/docs/alerts", "docs/alerts.md"],
]);
const page = (path) => read(path === "/" ? "index.html" : path.slice(1) + ".html");

test("llms.txt and HTML expose the same Markdown pages", () => {
  const index = read("llms.txt");
  const headers = read("_headers").replaceAll("\r\n", "\n");
  assert.match(index, /^# EVE Sentry\s+> .*EVE Online/);
  for (const [path, file] of versions) {
    const href = origin + "/" + file;
    assert.ok(index.includes("](" + href + ")"), file);
    const rules = headers.split("\n\n").find((block) => block.startsWith("/" + file + "\n"));
    assert.ok(rules?.includes("Content-Type: text/markdown") && rules.includes(`Link: <${path}>; rel="canonical"`), file);
    const alternate = page(path).match(/<link [^>]*type="text\/markdown"[^>]*>/)?.[0];
    assert.ok(alternate?.includes('rel="alternate"') && alternate.includes('href="' + href + '"'), path);
    assert.match(read(file), /^# .+/);
  }
});

test("public Markdown links resolve to exported guides, sections and images", () => {
  for (const file of ["llms.txt", ...versions.values()]) {
    const body = read(file);
    assert.doesNotMatch(body, /<a id=|\.{2}\/\.{2}\/docs\/images|<script\b/);
    for (const [, href] of body.matchAll(/\]\(([^)]+)\)/g)) {
      const url = new URL(href);
      assert.equal(url.protocol, "https:", href);
      if (url.origin !== origin) {
        assert.equal(url.hostname, "github.com", href);
        continue;
      }
      if (url.pathname === "/download/latest") continue;
      if (versions.has(url.pathname)) {
        if (url.hash) {
          const id = decodeURIComponent(url.hash.slice(1));
          assert.ok(page(url.pathname).includes('id="' + id + '"'), href);
        }
      } else {
        assert.ok(existsSync(new URL(url.pathname.slice(1), output)), href);
      }
    }
  }
});

test("usage requirements and every published answer are available without JavaScript", () => {
  const html = page("/docs");
  const product = read("index.md");
  for (const [name, capture, server] of [
    ["本地监控", "需要", "无需"],
    ["团队上报", "需要", "需要"],
    ["只收预警", "无需", "需要"],
  ]) {
    const row = html.match(/<tr>.*?<\/tr>/gs)?.find((line) => line.includes(name));
    assert.ok(row?.replace(/<[^>]*>/g, "").endsWith(capture + server), name);
    assert.ok(product.split("\n").some((line) => line.includes("[" + name + "]") &&
      line.includes("| " + capture + " | " + server + " |")), name);
  }
  const faq = JSON.parse(html.match(/<script type="application\/ld\+json">(.+?)<\/script>/s)[1]);
  const markdown = read("docs.md");
  for (const answer of faq.mainEntity) {
    assert.ok(markdown.includes("## " + answer.name));
    assert.ok(markdown.includes(answer.acceptedAnswer.text));
    assert.ok(markdown.includes(answer.url));
  }
});
