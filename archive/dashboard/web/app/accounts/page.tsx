"use client";

import { useCallback, useEffect, useState } from "react";
import { api, AccountOut, AccountCreate, SyncResult } from "@/lib/api";
import PlaidLinkButton from "@/components/PlaidLinkButton";

interface SyncState {
  loading: boolean;
  result?: SyncResult;
  error?: string;
}

const emptyForm: AccountCreate = {
  name: "",
  institution: "",
  source_type: "plaid",
  base_currency: "USD",
};

export default function AccountsPage() {
  const [accounts, setAccounts] = useState<AccountOut[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<AccountCreate>(emptyForm);
  const [creating, setCreating] = useState(false);
  const [syncState, setSyncState] = useState<Record<number, SyncState>>({});

  const load = useCallback(() => {
    api
      .accounts()
      .then(setAccounts)
      .catch((e) => setError(String(e)));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    setError(null);
    try {
      await api.createAccount(form);
      setShowForm(false);
      setForm(emptyForm);
      load();
    } catch (e) {
      setError(String(e));
    } finally {
      setCreating(false);
    }
  };

  const handleSync = async (accountId: number) => {
    setSyncState((s) => ({ ...s, [accountId]: { loading: true } }));
    try {
      const result = await api.syncPlaid(accountId);
      setSyncState((s) => ({ ...s, [accountId]: { loading: false, result } }));
    } catch (e) {
      setSyncState((s) => ({
        ...s,
        [accountId]: { loading: false, error: String(e) },
      }));
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Accounts</h1>
        <button
          onClick={() => {
            setShowForm((v) => !v);
            setForm(emptyForm);
          }}
          className="rounded bg-gray-900 px-4 py-1.5 text-sm text-white hover:bg-gray-700"
        >
          {showForm ? "Cancel" : "+ Add Account"}
        </button>
      </div>

      {error && <p className="text-sm text-red-600">{error}</p>}

      {showForm && (
        <form
          onSubmit={handleCreate}
          className="rounded border bg-gray-50 p-4 space-y-3"
        >
          <h2 className="text-sm font-medium">New account</h2>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs text-gray-500">Name</label>
              <input
                required
                value={form.name}
                onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                className="w-full rounded border px-2 py-1 text-sm"
                placeholder="Fidelity"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-gray-500">
                Institution
              </label>
              <input
                required
                value={form.institution}
                onChange={(e) =>
                  setForm((f) => ({ ...f, institution: e.target.value }))
                }
                className="w-full rounded border px-2 py-1 text-sm"
                placeholder="Fidelity Investments"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-gray-500">Source</label>
              <select
                value={form.source_type}
                onChange={(e) =>
                  setForm((f) => ({
                    ...f,
                    source_type: e.target.value as "plaid" | "csv",
                    base_currency: e.target.value === "csv" ? "GBP" : "USD",
                  }))
                }
                className="w-full rounded border px-2 py-1 text-sm"
              >
                <option value="plaid">Plaid (US)</option>
                <option value="csv">CSV Import</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-gray-500">
                Currency
              </label>
              <select
                value={form.base_currency}
                onChange={(e) =>
                  setForm((f) => ({ ...f, base_currency: e.target.value }))
                }
                className="w-full rounded border px-2 py-1 text-sm"
              >
                <option value="USD">USD</option>
                <option value="GBP">GBP</option>
              </select>
            </div>
          </div>
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={creating}
              className="rounded bg-blue-600 px-4 py-1.5 text-sm text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {creating ? "Creating…" : "Create Account"}
            </button>
          </div>
        </form>
      )}

      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b text-left text-gray-500">
            <th className="py-2">Name</th>
            <th>Institution</th>
            <th>Source</th>
            <th>Currency</th>
            <th>Status</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {accounts.map((a) => {
            const sync = syncState[a.id];
            return (
              <tr key={a.id} className="border-b">
                <td className="py-2 font-medium">{a.name}</td>
                <td className="text-gray-600">{a.institution}</td>
                <td>
                  <span className="rounded bg-gray-100 px-2 py-0.5 text-xs">
                    {a.source_type}
                  </span>
                </td>
                <td>{a.base_currency}</td>
                <td>
                  {a.source_type === "plaid" ? (
                    a.linked ? (
                      <span className="text-xs text-green-600">Connected</span>
                    ) : (
                      <span className="text-xs text-amber-600">Not linked</span>
                    )
                  ) : (
                    <span className="text-xs text-gray-400">CSV</span>
                  )}
                </td>
                <td className="py-1">
                  {a.source_type === "plaid" && !a.linked && (
                    <PlaidLinkButton accountId={a.id} onLinked={load} />
                  )}
                  {a.source_type === "plaid" && a.linked && (
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => handleSync(a.id)}
                        disabled={sync?.loading}
                        className="rounded border px-3 py-1 text-xs hover:bg-gray-50 disabled:opacity-50"
                      >
                        {sync?.loading ? "Syncing…" : "Sync Holdings"}
                      </button>
                      {sync?.result && (
                        <span className="text-xs text-green-600">
                          {sync.result.holdings} holdings,{" "}
                          {sync.result.transactions} txns
                        </span>
                      )}
                      {sync?.error && (
                        <span className="text-xs text-red-600">
                          {sync.error}
                        </span>
                      )}
                    </div>
                  )}
                </td>
              </tr>
            );
          })}
          {accounts.length === 0 && (
            <tr>
              <td colSpan={6} className="py-6 text-center text-sm text-gray-400">
                No accounts yet. Add one above.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      <p className="text-sm text-gray-500">
        Plaid accounts (US/Fidelity) connect via the Plaid Link flow. CSV
        accounts (Scottish Widows) import via the CSV importer.
      </p>
    </div>
  );
}
