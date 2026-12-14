import type { Metadata } from "next";
import "../../options.css";
import "../../paper.css";
import { PaperPage } from "@/components/PaperPage";

export const metadata: Metadata = { title: "MICH paper" };

export default function Page() {
  return <PaperPage />;
}
