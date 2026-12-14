import type { Metadata } from "next";
import "../../options.css";
import "../../paper.css";
import "../../compose.css";
import { ComposePage } from "@/components/compose/ComposePage";

export const metadata: Metadata = { title: "MICH compose" };

export default function Page() {
  return <ComposePage />;
}
