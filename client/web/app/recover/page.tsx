import { AccessLayout } from '@/features/auth/access-form';
import { ResetForm } from '@/features/auth/recovery';

export const metadata = { title: 'Reset password' };

export default function Recover() {
  return (
    <AccessLayout>
      <ResetForm />
    </AccessLayout>
  );
}
