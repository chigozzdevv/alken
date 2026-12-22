'use client';
import { BatteryCharging, ChevronRight, Factory, Plus, Sun, Warehouse } from 'lucide-react';
import styles from './assets.module.css';
import { AssetDialogLink } from '@/features/assets/asset-navigation';
import { useState } from 'react';
import { marketName, templates } from '@/lib/catalog';
import { useRead, type Asset } from '@/lib/customer';
import { Waiting, useWorkspace } from '@/features/workspace/shell';

const icons = { storage: BatteryCharging, producer: Sun, consumer: Factory };
const power = { storage: 'power_mw', producer: 'connection_mw', consumer: 'max_mw' };
const capacity = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 6 });

function AssetRow({ asset }: { asset: Asset }) {
  const Icon = icons[asset.template];
  return (
    <a className={styles.item} href={'/dashboard/assets/' + asset.id}>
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
      <span className={styles.capacity}>
        {capacity.format(Number(asset.asset[power[asset.template]]))} MW
      </span>
      <span className={styles.status} data-active={asset.status === 'active'}>
        {asset.status === 'active' ? 'Active' : 'Scheduling stopped'}
      </span>
      <ChevronRight size={16} aria-hidden />
    </a>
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
          <AssetDialogLink className="btn" href="/dashboard/assets/new">
            <Plus size={16} aria-hidden /> Add asset
          </AssetDialogLink>
        )}
      </div>
      {!data ? (
        <Waiting error={error} retry={refresh} />
      ) : !data.length && offset ? (
        <p>No more assets.</p>
      ) : !data.length ? (
        <div className={styles.empty}>
          <Warehouse size={26} strokeWidth={1.6} aria-hidden />
          <h2>No assets yet</h2>
          {canEdit && <p>Add a battery, renewable plant or flexible load to request a schedule.</p>}
        </div>
      ) : (
        <section aria-label="Registered assets" className={styles.list}>
          <div className={styles.labels} aria-hidden>
            <span>Asset</span>
            <span>Market</span>
            <span>Capacity</span>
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
