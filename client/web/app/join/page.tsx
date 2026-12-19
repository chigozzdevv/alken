import type { Metadata } from 'next';
import { JoinWorkspace } from '@/features/auth/join-workspace';

export const metadata: Metadata = {
  title: 'Join a workspace',
  referrer: 'no-referrer',
  robots: { index: false, follow: false },
};

export default function Join() {
  return <JoinWorkspace />;
}
