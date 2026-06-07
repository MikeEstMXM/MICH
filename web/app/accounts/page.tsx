"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

export default function AccountsPage() {
  const [accounts, setAccounts] = useState<any[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.accounts().then(setAccounts).catch((e) => setError(String(e)));
  }, []);

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Accounts</h1>
      {error && <p className="text-sm text-red-600">{error}</p>}
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b text-left text-gray-500">
            <th className="py-2">Name</th>
            <th>Institution</th>
            <th>Source</th>
            <th>Currency</th>
          </tr>
        </thead>
        <tbody>
          {accounts.map((a) => (
            <tr key={a.id} className="border-b">
              <td className="py-2">{a.name}</td>
              <td>{a.institution}</td>
              <td>
                <span className="rounded bg-gray-100 px-2 py-0.5 text-xs">{a.source_type}</span>
              </td>
              <td>{a.base_currency}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-sm text-gray-500">
        Plaid (Fidelity) links via the Plaid flow; CSV accounts (Scottish Widows) import via the
        generic CSV importer.
      </p>
    </div>
  );
}
