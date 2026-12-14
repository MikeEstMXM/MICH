import type { Metadata } from "next";
import "../options.css";
import { Options } from "@/components/Options";

export const metadata: Metadata = { title: "MICH options" };

export default function Page() {
  return <Options />;
}
