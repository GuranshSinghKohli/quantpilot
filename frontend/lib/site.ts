import type { Metadata } from "next";

export const siteUrl = new URL(
  process.env.SITE_URL || "https://quantpilot-qhg4.vercel.app"
);

export function pageMetadata(path: string, title: string, description: string): Metadata {
  return {
    title,
    description,
    alternates: { canonical: path },
    openGraph: {
      type: "website",
      siteName: "QuantPilot",
      url: path,
      title,
      description,
      images: [{
        url: "/eval-lab.png",
        width: 1200,
        height: 630,
        alt: "QuantPilot Eval Lab: an observational comparison of grounded and ungrounded trading agents",
      }],
    },
    twitter: { card: "summary_large_image" },
  };
}
