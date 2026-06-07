"use client";

import type { Currency } from "@/lib/api";

const OPTIONS: Currency[] = ["USD", "GBP"];

export function CurrencyToggle({
  value,
  onChange,
}: {
  value: Currency;
  onChange: (c: Currency) => void;
}) {
  return (
    <div className="inline-flex overflow-hidden rounded-md border">
      {OPTIONS.map((c) => (
        <button
          key={c}
          onClick={() => onChange(c)}
          className={`px-3 py-1 text-sm ${
            value === c ? "bg-gray-900 text-white" : "bg-white text-gray-700"
          }`}
        >
          {c}
        </button>
      ))}
    </div>
  );
}
