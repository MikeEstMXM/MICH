"use client";

import { useEffect, useState } from "react";
import { api, type BenchmarkResponse, type Currency } from "@/lib/api";
import { CurrencyToggle } from "@/components/CurrencyToggle";

export default function BenchmarksPage() {
  const [base, setBase] = useState<Currency>("USD");
  const [benchmarks, setBenchmarks] = useState<any[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [data, setData] = useState<BenchmarkResponse | null>(null);

  useEffect(() => {
    api.benchmarks().then((b) => {
      setBenchmarks(b);
      if (b.length && selected == null) setSelected(b[0].id);
    });
  }, []);

  useEffect(() => {
    if (selected == null) return;
    api.portfolioVsBenchmark(selected, base).then(setData).catch(() => setData(null));
  }, [selected, base]);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Benchmarking</h1>
        <CurrencyToggle value={base} onChange={setBase} />
      </div>

      <select
        className="rounded border px-3 py-2 text-sm"
        value={selected ?? ""}
        onChange={(e) => setSelected(Number(e.target.value))}
      >
        {benchmarks.map((b) => (
          <option key={b.id} value={b.id}>
            {b.name} ({b.symbol})
          </option>
        ))}
      </select>

      {data && (
        <div className="grid grid-cols-3 gap-4">
          <Stat label="Portfolio return" value={data.portfolio_return_pct} />
          <Stat label="Benchmark return" value={data.benchmark_return_pct} />
          <Stat label="Excess return" value={data.excess_return_pct} />
        </div>
      )}

      <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800">
        {data?.caveat ??
          "Benchmarking in v1 is approximate: cash flows are not yet netted out."}
      </div>

      {data?.warnings && data.warnings.length > 0 && (
        <p className="text-sm text-gray-500">{data.warnings.join("; ")}</p>
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="rounded-lg border bg-white p-4">
      <p className="text-xs text-gray-500">{label}</p>
      <p className="text-xl font-semibold">
        {value != null ? `${value > 0 ? "+" : ""}${value.toFixed(2)}%` : "—"}
      </p>
    </div>
  );
}
