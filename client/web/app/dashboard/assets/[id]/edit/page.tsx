'use client';

import { useParams } from 'next/navigation';
import { AssetForm, type RegisteredAsset } from '@/features/assets/asset-form';
import { Waiting } from '@/features/workspace/shell';
import { useRead } from '@/lib/customer';

export default function EditAsset() {
  const { id } = useParams<{ id: string }>();
  const { data, error, refresh } = useRead<RegisteredAsset>('assets/' + id);
  return data ? <AssetForm key={id} current={data} /> : <Waiting error={error} retry={refresh} />;
}
