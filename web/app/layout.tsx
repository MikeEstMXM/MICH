import "./globals.css";
import Link from "next/link";
import type { ReactNode } from "react";

export const metadata = {
  title: "MICH — Portfolio Dashboard",
  description: "Consolidated multi-account portfolio dashboard",
};

const nav = [
  { href: "/", label: "Dashboard" },
  { href: "/allocation", label: "Allocation" },
  { href: "/benchmarks", label: "Benchmarks" },
  { href: "/accounts", label: "Accounts" },
];

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <div className="min-h-screen">
          <header className="border-b bg-white">
            <nav className="mx-auto flex max-w-5xl items-center gap-6 px-6 py-4">
              <span className="font-semibold">MICH</span>
              {nav.map((n) => (
                <Link key={n.href} href={n.href} className="text-sm text-gray-600 hover:text-gray-900">
                  {n.label}
                </Link>
              ))}
            </nav>
          </header>
          <main className="mx-auto max-w-5xl px-6 py-8">{children}</main>
        </div>
      </body>
    </html>
  );
}
