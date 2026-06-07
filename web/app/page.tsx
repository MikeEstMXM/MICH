"use client";

import { useEffect, useState } from "react";
import { api, type Currency, type ValueSeries } from "@/lib/api";
import { CurrencyToggle } from "@/components/CurrencyToggle";
import { Sparkline } from "@/components/Sparkline";

export default function Dashboard() {
  const [base, setBase] = useState<Currency>("USD");
  const [data, setData] = useState<ValueSeries | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    api
      .valueOverTime(base)
      .then(setData)
      .catch((e) => setError(String(e)));
  }, [base]);

  const latest = data?.series.at(-1)?.total;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Total Portfolio Value</h1>
        <CurrencyToggle value={base} onChange={setBase} />
      </div>

      {error && <p className="text-sm text-red-600">Not signed in or API error: {error}</p>}

      <div className="rounded-lg border bg-white p-6">
        <div className="mb-4 text-3xl font-bold">
          {latest != null
            ? new Intl.NumberFormat("en", { style: "currency", currency: base }).format(latest)
            : "—"}
        </div>
        <Sparkline points={data?.series ?? []} />
      </div>

      {data?.warnings && data.warnings.length > 0 && (
        <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800">
          <p className="font-medium">Data caveats</p>
          <ul className="list-disc pl-5">
            {data.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
