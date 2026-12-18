import type { Metadata } from 'next';
import { AccessLayout } from '@/features/auth/access-form';
import { ResetForm } from '@/features/auth/recovery';

export const metadata: Metadata = {
  title: 'Reset password',
  referrer: 'no-referrer',
  robots: { index: false, follow: false },
};

export default function Recover() {
  return (
    <AccessLayout>
      <ResetForm />
    </AccessLayout>
  );
}
