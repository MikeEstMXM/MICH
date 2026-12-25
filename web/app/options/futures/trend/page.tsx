import type { Metadata } from "next";
import "../../../options.css";
import "../../../paper.css";
import "../../../futures.css";
import { FuturesPage } from "@/components/futures/FuturesPage";

export const metadata: Metadata = { title: "Market futures \u00b7 MICH" };

export default function Page() {
  return <FuturesPage view="trend" />;
}
