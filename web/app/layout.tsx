import type { Metadata, Viewport } from "next";
import "./globals.css";
import "./sim.css";

export const metadata: Metadata = {
  title: "MICH Sim",
  description: "Simulate a portfolio of Nasdaq stocks, delisted ones included, over any period since 2016.",
  robots: { index: false, follow: false }, // decision: not indexed until the owner says otherwise (see docs/decisions.md)
  appleWebApp: { capable: true, title: "MICH Sim" },
};
export const viewport: Viewport = {
  width: "device-width", initialScale: 1, viewportFit: "cover",
  themeColor: [{ media: "(prefers-color-scheme: light)", color: "#faf5ee" }, { media: "(prefers-color-scheme: dark)", color: "#0a0830" }],
};

// Sets Day or Dusk before first paint: saved choice, else the system setting.
const themeScript = `try{var t=localStorage.getItem('mich-theme')||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');document.documentElement.dataset.theme=t}catch(e){}`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en-GB" data-theme="light" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: themeScript }} /></head>
      <body>{children}</body>
    </html>
  );
}
