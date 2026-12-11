import { Features } from '@site/components/landing/features';
import { Footer } from '@site/components/landing/footer';
import { Hero } from '@site/components/landing/hero';

export default function HomePage() {
  return (
    <main className="flex flex-1 flex-col">
      <Hero />
      <Features />
      <Footer />
    </main>
  );
}
