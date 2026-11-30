"use client";

import { useEffect, useState } from "react";
import { api, type AllocationResponse, type Currency } from "@/lib/api";
import { CurrencyToggle } from "@/components/CurrencyToggle";

const DIMENSIONS = [
  { key: "sector", label: "Sector" },
  { key: "cap", label: "Market Cap" },
  { key: "type", label: "Instrument Type" },
];

export default function AllocationPage() {
  const [base, setBase] = useState<Currency>("USD");
  const [dimension, setDimension] = useState("type");
  const [data, setData] = useState<AllocationResponse | null>(null);

  useEffect(() => {
    api.allocation(dimension, base).then(setData).catch(() => setData(null));
  }, [dimension, base]);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Allocation vs Target</h1>
        <CurrencyToggle value={base} onChange={setBase} />
      </div>

      <div className="flex gap-2">
        {DIMENSIONS.map((d) => (
          <button
            key={d.key}
            onClick={() => setDimension(d.key)}
            className={`rounded border px-3 py-1 text-sm ${
              dimension === d.key ? "bg-gray-900 text-white" : "bg-white"
            }`}
          >
            {d.label}
          </button>
        ))}
      </div>

      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b text-left text-gray-500">
            <th className="py-2">Category</th>
            <th>Actual %</th>
            <th>Target %</th>
            <th>Drift</th>
          </tr>
        </thead>
        <tbody>
          {data?.rows.map((r) => (
            <tr key={r.category} className="border-b">
              <td className="py-2">{r.category}</td>
              <td>{r.actual_pct.toFixed(1)}%</td>
              <td>{r.target_pct != null ? `${r.target_pct.toFixed(1)}%` : "—"}</td>
              <td className={r.drift_pct && r.drift_pct < 0 ? "text-red-600" : "text-green-700"}>
                {r.drift_pct != null ? `${r.drift_pct > 0 ? "+" : ""}${r.drift_pct.toFixed(1)}%` : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {data?.warnings && data.warnings.length > 0 && (
        <p className="text-sm text-amber-700">{data.warnings.join("; ")}</p>
      )}
    </div>
  );
}
