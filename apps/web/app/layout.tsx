import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import type { ReactNode } from "react";
import "./globals.css";
import { Providers } from "./providers";

// One family for everything (docs/ui-redesign-v3.md section 1): Inter, variable.
const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });

export const metadata: Metadata = {
  title: "Design Review Canvas",
  description: "Four AI reviewers check your PDF drawing set like a seasoned drafter, before you issue it.",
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
