'use client';
import { BatteryCharging, ChevronRight, Factory, Plus, Sun } from 'lucide-react';
import styles from './asset-list.module.css';
import Link from 'next/link';
import { useState } from 'react';
import { marketName, templates } from '@/lib/catalog';
import { useRead, type Asset } from '@/lib/customer';
import { Waiting, useWorkspace } from '@/features/workspace/shell';

const icons = { storage: BatteryCharging, producer: Sun, consumer: Factory };

function AssetRow({ asset }: { asset: Asset }) {
  const Icon = icons[asset.template];
  return (
    <Link className={styles.item} href={'/dashboard/assets/' + asset.id}>
      <div className={styles.identity}>
        <span className={styles.icon}>
          <Icon size={19} aria-hidden />
        </span>
        <div>
          <b>{asset.name || templates[asset.template]}</b>
          {asset.name && <p>{templates[asset.template]}</p>}
        </div>
      </div>
      <span className={styles.market}>{marketName(asset.market)}</span>
      <span className={styles.status}>
        {asset.status === 'active' ? 'Active' : 'Scheduling stopped'}
      </span>
      <ChevronRight size={16} aria-hidden />
    </Link>
  );
}

export default function Assets() {
  const { canEdit } = useWorkspace();
  const [offset, setOffset] = useState(0);
  const { data, error, refresh } = useRead<Asset[]>('assets?limit=51&offset=' + offset);
  return (
    <>
      <div className="split">
        <h1>Assets</h1>
        {canEdit && (
          <Link className="btn" href="/dashboard/assets/new">
            <Plus size={16} aria-hidden /> Add asset
          </Link>
        )}
      </div>
      {!data ? (
        <Waiting error={error} retry={refresh} />
      ) : !data.length ? (
        <p>{offset ? 'No more assets.' : 'No assets yet.'}</p>
      ) : (
        <section aria-label="Registered assets">
          <div className={styles.labels} aria-hidden>
            <span>Asset</span>
            <span>Market</span>
            <span>Status</span>
          </div>
          {data.slice(0, 50).map((asset) => (
            <AssetRow key={asset.id} asset={asset} />
          ))}
        </section>
      )}
      {(offset > 0 || data?.length === 51) && (
        <div className="actions">
          {offset > 0 && (
            <button className="text" onClick={() => setOffset(offset - 50)}>
              Previous
            </button>
          )}
          {data?.length === 51 && (
            <button className="text" onClick={() => setOffset(offset + 50)}>
              Next
            </button>
          )}
        </div>
      )}
    </>
  );
}
