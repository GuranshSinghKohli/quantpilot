import type { MetadataRoute } from "next";
import { siteUrl } from "@/lib/site";

export default function sitemap(): MetadataRoute.Sitemap {
  return ["/", "/lab", "/research"].map(path => ({ url: new URL(path, siteUrl).href }));
}
