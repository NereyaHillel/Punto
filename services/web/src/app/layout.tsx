import type { Metadata, Viewport } from "next";
import { IBM_Plex_Sans_Hebrew, Secular_One } from "next/font/google";

import "./globals.css";

// Downloaded at build time and served by web itself.
const plex = IBM_Plex_Sans_Hebrew({
  weight: ["400", "500", "600", "700"],
  subsets: ["hebrew", "latin"],
  variable: "--font-plex",
});
const sign = Secular_One({
  weight: "400",
  subsets: ["hebrew", "latin"],
  variable: "--font-sign",
});

export const metadata: Metadata = {
  title: "Punto",
  description: "האם האוטובוס באמת בדרך, וכמה לסמוך על הדקות.",
};

export const viewport: Viewport = {
  themeColor: "#f2f4f7",
  // An open keyboard makes the page shorter instead of covering the message box.
  interactiveWidget: "resizes-content",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="he" dir="rtl" className={`${plex.variable} ${sign.variable} antialiased`}>
      <body>{children}</body>
    </html>
  );
}
