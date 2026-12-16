import { ArrowRight } from 'lucide-react';
import { Header, Footer } from '@/features/landing/header';
import { audiences } from '@/lib/catalog';
import '@/styles/landing.css';

export const metadata = { title: 'Solutions' };
export default function Solutions() {
  return (
    <>
      <Header />
      <main id="main" className="wrap intro">
        <h1>Who uses Alken?</h1>
        <p>
          Start with the equipment you operate. Alken models one battery, renewable plant with storage or
          flexible load at a time.
        </p>
        {audiences.map((a) => (
          <section key={a.name} className="solution">
            <h2 style={{ fontSize: 'clamp(26px,2.5vw,44px)' }}>{a.name}</h2>
            <p>{a.text}</p>
          </section>
        ))}
        <div className="actions">
          <a className="btn" href="/signup">
            Get started <ArrowRight size={18} />
          </a>
        </div>
      </main>
      <Footer />
    </>
  );
}
