import type { MetadataRoute } from "next";
import { SITE_URL, sitePages } from "./_lib/site";

export const dynamic = "force-static";

export default function sitemap(): MetadataRoute.Sitemap {
  return Object.values(sitePages).map(({ path }) => ({ url: SITE_URL + path }));
}
