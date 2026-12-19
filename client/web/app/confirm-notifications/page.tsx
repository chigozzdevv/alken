import type { Metadata } from 'next';
import { AccessLayout } from '@/features/auth/access-form';
import { ConfirmNotifications } from '@/features/auth/confirm-notifications';

export const metadata: Metadata = {
  title: 'Confirm email notifications',
  referrer: 'no-referrer',
  robots: { index: false, follow: false },
};

export default function ConfirmNotificationsPage() {
  return (
    <AccessLayout>
      <ConfirmNotifications />
    </AccessLayout>
  );
}
