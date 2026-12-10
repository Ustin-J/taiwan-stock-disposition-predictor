import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "台股處置預測終端 | Taiwan Stock Disposition Predictor",
  description:
    "Taiwan Stock Disposition Predictor — 台股注意股聽牌倒推、處置進度監控、處置日報與處置前後統計量化終端",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-Hant" className="dark">
      <body className="min-h-screen bg-[#0B0E14] text-slate-200 antialiased selection:bg-amber-500/30 selection:text-amber-200">
        {children}
      </body>
    </html>
  );
}
