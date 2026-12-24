import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import AppFrame from "@/components/AppFrame";
import AppProvider from "@/components/AppProvider";
import "./globals.css";

export const metadata: Metadata = {
  title: "CraveGenie — Your Cravings. One Intelligent Genie.",
  description:
    "CraveGenie is an AI food-ordering assistant. Tell the Genie what you crave, and order from real restaurants with your diet, allergens and budget respected.",
};

export const viewport: Viewport = {
  themeColor: "#fff8f8",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="antialiased">
        <AppProvider>
          <AppFrame>{children}</AppFrame>
        </AppProvider>
      </body>
    </html>
  );
}
