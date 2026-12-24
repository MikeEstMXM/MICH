import type { Metadata } from "next";
import "../../options.css";
import "../../paper.css";
import "../../sentiment.css";
import { SentimentPage } from "@/components/sentiment/SentimentPage";

export const metadata: Metadata = { title: "MICH sentiment" };

export default function Page() {
  return <SentimentPage />;
}
