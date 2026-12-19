'use client';

import { useCallback, useState } from 'react';

type Selection = { market: string; product: string; day?: string };

export function useMarketPreference(org: string) {
  const key = 'alken-market-' + org;
  const [current, set] = useState<Selection | undefined>(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null');
      if (
        typeof saved?.market === 'string' &&
        typeof saved.product === 'string' &&
        (!saved.day || /^\d{4}-\d{2}-\d{2}$/.test(saved.day))
      )
        return saved;
    } catch {
      return undefined;
    }
  });
  const save = useCallback(
    (selection: Selection) => {
      set(selection);
      try {
        sessionStorage.setItem(key, JSON.stringify(selection));
      } catch {
        return;
      }
    },
    [key],
  );
  return [current, save] as const;
}
