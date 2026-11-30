"use client";

import { useCallback, useEffect, useState } from "react";
import { usePlaidLink } from "react-plaid-link";
import { api } from "@/lib/api";

interface Props {
  accountId: number;
  onLinked: () => void;
}

export default function PlaidLinkButton({ accountId, onLinked }: Props) {
  const [token, setToken] = useState<string>("");
  const [exchanging, setExchanging] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getLinkToken()
      .then((r) => setToken(r.link_token))
      .catch((e) => setError(String(e)));
  }, []);

  const onSuccess = useCallback(
    async (publicToken: string) => {
      setExchanging(true);
      try {
        await api.exchangeToken(accountId, publicToken);
        onLinked();
      } catch (e) {
        setError(String(e));
        setExchanging(false);
      }
    },
    [accountId, onLinked],
  );

  const { open, ready } = usePlaidLink({ token, onSuccess });

  if (error)
    return <span className="text-xs text-red-600">{error}</span>;

  return (
    <button
      onClick={() => open()}
      disabled={!ready || exchanging}
      className="rounded bg-blue-600 px-3 py-1 text-xs text-white hover:bg-blue-700 disabled:opacity-50"
    >
      {exchanging ? "Saving…" : !ready ? "Loading…" : "Connect"}
    </button>
  );
}
