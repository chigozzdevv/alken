import { AssetDialog } from '@/features/assets/asset-dialog';
import Assets from '../../asset-list';

export const metadata = { title: 'Edit asset' };

export default async function EditAsset({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <>
      <Assets />
      <AssetDialog assetId={id} />
    </>
  );
}
