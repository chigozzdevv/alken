import { AssetOverlay } from '@/features/assets/asset-navigation';
import { Shell } from '@/features/workspace/shell';
import '@/styles/workspace.css';
import '@/styles/shell.css';
export const metadata = {
  title: { default: 'Workspace', template: '%s · Alken' },
  robots: { index: false, follow: false },
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <Shell>
      {children}
      <AssetOverlay />
    </Shell>
  );
}
