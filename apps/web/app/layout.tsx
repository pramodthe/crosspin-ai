import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import type { ReactNode } from "react";
import "./globals.css";
import { Providers } from "./providers";

// One family for everything (docs/ui-redesign-v3.md section 1): Inter, variable.
const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });

export const metadata: Metadata = {
  title: "Crosspin AI — where your team and AI agents review drawings together",
  description: "Mark up PDF sheets at true scale, overlay disciplines on their gridlines, track every issue to resolution — with AI reviewers checking the whole set alongside you.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
};

// Set the colour theme before the first paint: light unless the person chose dark.
const themeScript = `(function(){try{var t=localStorage.getItem("drc.theme");document.documentElement.setAttribute("data-theme",t==="dark"?"dark":"light")}catch(e){document.documentElement.setAttribute("data-theme","light")}})();`;

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en-AU" className={inter.variable} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
