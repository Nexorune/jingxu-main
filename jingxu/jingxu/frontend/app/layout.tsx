import type { Metadata } from "next";
import AppShell from "@/components/AppShell";
import { PRODUCT_TITLE, PRODUCT_DESCRIPTION, PRODUCT_ICON } from "@/config/brand";
import "./globals.css";

export const metadata: Metadata = {
  title: PRODUCT_TITLE,
  description: PRODUCT_DESCRIPTION,
  icons: { icon: PRODUCT_ICON },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body
        className="antialiased"
      >
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
