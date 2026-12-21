import type { Metadata } from "next";
import { Inter, JetBrains_Mono, Orbitron } from "next/font/google";
import "./globals.css";

const sans = Inter({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const mono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  variable: "--font-mono",
  display: "swap",
});

const wordmark = Orbitron({
  subsets: ["latin"],
  weight: ["700", "900"],
  variable: "--font-wordmark",
  display: "swap",
});

export const metadata: Metadata = {
  title: "QuantPilot: research agents and a knowledge-graph grounding eval",
  description:
    "A data and AI systems project: source-backed LangGraph research agents, and a paired experiment testing whether knowledge-graph grounding reduces LLM agent hallucination.",
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#0b0d10",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable} ${wordmark.variable}`}>
      <body className="min-h-screen bg-bg font-sans text-fg antialiased">{children}</body>
    </html>
  );
}
