import { AssetDialog } from '@/features/assets/asset-dialog';
import Assets from '../asset-list';

export const metadata = { title: 'Add asset' };

export default function NewAsset() {
  return (
    <>
      <Assets />
      <AssetDialog />
    </>
  );
}
