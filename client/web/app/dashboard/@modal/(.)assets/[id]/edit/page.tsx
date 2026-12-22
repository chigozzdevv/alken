import { AssetDialog } from '@/features/assets/asset-dialog';

export default async function EditAsset({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AssetDialog assetId={id} intercepted />;
}
