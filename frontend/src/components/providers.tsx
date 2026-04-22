"use client";

import { ThemeProvider } from "next-themes";
import CyanCursor from "@/components/CyanCursor";

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider attribute="data-theme" defaultTheme="dark" enableSystem={false}>
      <CyanCursor />
      {children}
    </ThemeProvider>
  );
}
