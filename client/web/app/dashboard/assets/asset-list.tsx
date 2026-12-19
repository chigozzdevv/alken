'use client';
import Link from 'next/link';
import { useState } from 'react';
import { marketName, templates } from '@/lib/catalog';
import { useRead, type Asset } from '@/lib/customer';
import { Waiting, useWorkspace } from '@/features/workspace/shell';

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
            Add asset
          </Link>
        )}
      </div>
      <section className="panel stack">
        <h2>Registered equipment</h2>
        {!data ? (
          <Waiting error={error} retry={refresh} />
        ) : !data.length ? (
          <p>
            {canEdit
              ? 'Register your first asset to set its limits and plan an operating day.'
              : 'No registered equipment yet.'}
          </p>
        ) : (
          data.slice(0, 50).map((asset) => (
            <Link className="row" key={asset.id} href={'/dashboard/assets/' + asset.id}>
              <div>
                <b>{asset.name || templates[asset.template]}</b>
                <p>{marketName(asset.market)}</p>
              </div>
              <span>{templates[asset.template]}</span>
              <span>{asset.status === 'active' ? 'Active' : 'Scheduling stopped'} →</span>
            </Link>
          ))
        )}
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
      </section>
    </>
  );
}
