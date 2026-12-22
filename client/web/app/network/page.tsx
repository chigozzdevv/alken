import { Header } from '@/features/landing/header';
import { Footer } from '@/features/landing/footer';
import { Explorer } from './explorer';
import '@/styles/network.css';

export const metadata = {
  title: 'Network',
  description:
    'Explore market coverage, miner rankings and certified results on Alken’s Bittensor testnet.',
};

export default function Network() {
  return (
    <>
      <Header />
      <main id="main" className="wrap explorer">
        <Explorer />
      </main>
      <Footer />
    </>
  );
}
