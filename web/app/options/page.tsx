import type { Metadata } from "next";
import "../options.css";
import "../paper.css";
import "../compose.css";
import { Options } from "@/components/Options";

export const metadata: Metadata = { title: "MICH options" };

export default function Page() {
  return <Options />;
}
