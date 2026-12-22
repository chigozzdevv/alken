'use client';

import { ArrowUpRight, ChevronLeft } from 'lucide-react';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { AssetDialogLink, useAssetRoute } from '@/features/assets/asset-navigation';
import { request, useRead, useAction, type Job } from '@/lib/customer';
import { marketName, templates } from '@/lib/catalog';
import { Feedback, Waiting, useWorkspace } from '@/features/workspace/shell';
import { JobList } from '@/features/schedules/history';
import { AssetDetails, operatingLimits } from '@/features/assets/asset-details';
import type { RegisteredAsset } from '@/features/assets/asset-form';
import Assets from './asset-list';
import styles from './assets.module.css';

function Scheduling({ asset, onChange }: { asset: RegisteredAsset; onChange: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const action = useAction();
  const active = asset.status === 'active';

  function change() {
    void action.run(async () => {
      const path = 'assets/' + asset.id;
      if (active) {
        await request(path + '?revision=' + asset.revision, 'DELETE');
      } else {
        await request(path + '/resume', 'POST', { revision: asset.revision });
      }
      setConfirming(false);
      onChange();
    });
  }

  return (
    <section className={'stack ' + styles.scheduling}>
      <div className="split">
        <h2>Scheduling</h2>
        {!confirming && (
          <button
            className={active ? 'text danger' : 'btn secondary'}
            disabled={action.busy}
            onClick={() => (active ? setConfirming(true) : change())}
          >
            {active ? 'Stop scheduling' : 'Resume scheduling'}
          </button>
        )}
      </div>
      {!active && (
        <p>
          Resume to make new requests. Removed schedules, recurring rules and planner approvals will
          stay removed.
        </p>
      )}
      {confirming && (
        <>
          <p>
            Stop scheduling for {asset.name || templates[asset.template]}? This removes pending
            requests before their deadlines, recurring rules and planner approvals. Committed
            schedules and past results stay available.
          </p>
          <div className="actions">
            <button
              className="btn secondary"
              disabled={action.busy}
              onClick={() => setConfirming(false)}
            >
              Keep scheduling
            </button>
            <button className="text danger" disabled={action.busy} onClick={change}>
              Confirm stop
            </button>
          </div>
        </>
      )}
      <Feedback state={action} />
    </section>
  );
}

export default function AssetPage() {
  const { id, open } = useAssetRoute();
  return id ? <Asset key={id} id={id} editing={open} /> : <Assets />;
}

function Asset({ id, editing }: { id: string; editing: boolean }) {
  const { canEdit, markets, user } = useWorkspace();
  const { data, error, refresh } = useRead<RegisteredAsset>('assets/' + id);
  const history = useRead<Job[]>('assets/' + id + '/jobs');
  useEffect(() => {
    if (editing) return refresh;
  }, [editing, refresh]);
  if (!data) return <Waiting error={error} retry={refresh} />;
  const active = data.status === 'active';
  const ownerOnly = data.pending_publication && user.role !== 'owner';
  const market = markets.find((m) => m.market === data.market);
  return (
    <>
      <Link className="text" href="/dashboard/assets" aria-label="Back to assets">
        <ChevronLeft size={16} aria-hidden /> Assets
      </Link>
      <div className={'split ' + styles.title}>
        <h1>{data.name || templates[data.template]}</h1>
        {canEdit && (
          <div className="actions">
            {!ownerOnly && (
              <AssetDialogLink className="btn secondary" href={'/dashboard/assets/' + id + '/edit'}>
                Edit asset
              </AssetDialogLink>
            )}
            {active && (
              <Link className="btn" href={'/dashboard/schedules/new?asset=' + id}>
                Request schedule
              </Link>
            )}
          </div>
        )}
      </div>
      <section className={'panel stack ' + styles.limits}>
        <div className="split">
          <h2>
            {templates[data.template]} · {marketName(data.market)}
          </h2>
          <p className={styles.status} data-active={active}>
            {active ? 'Active' : 'Scheduling stopped'}
          </p>
        </div>
        {market && <AssetDetails values={operatingLimits(data, market.currency)} />}
        {canEdit && ownerOnly && (
          <p>Only the owner can edit or stop this asset while a public request is pending.</p>
        )}
        {canEdit && (
          <Link className="text" href={'/dashboard/replay?asset=' + id}>
            Test a past day <ArrowUpRight size={15} aria-hidden />
          </Link>
        )}
      </section>
      <section className="stack">
        <h2>Latest schedules</h2>
        {history.data ? (
          history.data.length ? (
            <JobList rows={history.data} />
          ) : (
            <p>No schedules yet.</p>
          )
        ) : (
          <Waiting error={history.error} retry={history.refresh} />
        )}
      </section>
      {canEdit && !ownerOnly && (
        <Scheduling
          key={id}
          asset={data}
          onChange={() => {
            refresh();
            history.refresh();
          }}
        />
      )}
    </>
  );
}
