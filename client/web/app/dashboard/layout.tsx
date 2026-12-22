import { Shell } from '@/features/workspace/shell';
import '@/styles/workspace.css';
import '@/styles/shell.css';
export const metadata = {
  title: { default: 'Workspace', template: '%s · Alken' },
  robots: { index: false, follow: false },
};
export default function Layout({
  children,
  modal,
}: {
  children: React.ReactNode;
  modal: React.ReactNode;
}) {
  return (
    <Shell>
      {children}
      {modal}
    </Shell>
  );
}
