'use client';

import { X } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { useLayoutEffect, useRef, useTransition } from 'react';
import { Waiting, useWorkspace } from '@/features/workspace/shell';
import { useAction, useRead } from '@/lib/customer';
import { AssetForm, type RegisteredAsset } from './asset-form';
import styles from './asset-dialog.module.css';

type Props = { assetId?: string; intercepted?: boolean };

export function AssetDialog({ assetId, intercepted }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const router = useRouter();
  const { canEdit, user, markets } = useWorkspace();
  const { data, error, refresh } = useRead<RegisteredAsset>(
    assetId && canEdit ? 'assets/' + encodeURIComponent(assetId) : null,
  );
  const action = useAction();
  const [leaving, navigate] = useTransition();
  const busy = leaving || action.busy;
  const restricted = data?.pending_publication && user.role !== 'owner';
  const unavailable = !markets.length || (data && !markets.some((m) => m.market === data.market));

  useLayoutEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  useLayoutEffect(() => {
    dialog.current?.querySelector('input')?.focus({ preventScroll: true });
  }, [data]);

  function close() {
    if (busy) return;
    if (intercepted) router.back();
    else
      router.replace(
        assetId ? '/dashboard/assets/' + encodeURIComponent(assetId) : '/dashboard/assets',
      );
  }

  function saved(id: string) {
    if (!dialog.current?.open) return;
    const asset = encodeURIComponent(id);
    const from = new URLSearchParams(location.search).get('from');
    navigate(() => {
      if (assetId && intercepted) router.back();
      else if (!assetId && from === 'request')
        router.replace('/dashboard/schedules/new?asset=' + asset);
      else if (!assetId && from === 'replay') router.replace('/dashboard/replay?asset=' + asset);
      else router.replace('/dashboard/assets/' + asset);
    });
  }

  return (
    <dialog
      className={styles.dialog}
      ref={dialog}
      aria-labelledby="asset-dialog-title"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <div className={styles.header}>
        <h2 id="asset-dialog-title">{assetId ? 'Edit asset' : 'Add asset'}</h2>
        <button type="button" aria-label="Close" onClick={close} disabled={busy}>
          <X size={19} aria-hidden />
        </button>
      </div>
      {!canEdit ? (
        <p>Only owners and editors can manage equipment.</p>
      ) : assetId && !data ? (
        <Waiting error={error} retry={refresh} />
      ) : restricted ? (
        <p>Only the owner can edit this asset while a public request is pending.</p>
      ) : unavailable ? (
        <p>Equipment settings are unavailable for this market.</p>
      ) : (
        <AssetForm
          key={assetId}
          current={data}
          action={action}
          busy={busy}
          close={close}
          saved={saved}
        />
      )}
    </dialog>
  );
}
