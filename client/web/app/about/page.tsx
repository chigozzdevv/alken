import { Header } from '@/features/landing/header';
import { Footer } from '@/features/landing/footer';
import { docs, network } from '@/lib/catalog';
import '@/styles/landing.css';

export const metadata = { title: 'About' };
export default function About() {
  return (
    <>
      <Header />
      <main id="main" className="wrap intro">
        <div>
          <h1>About Alken</h1>
          <p>
            Alken is a scheduling competition on the Bittensor testnet. Miners use electricity price
            forecasts to plan the next operating day. Validators compare their decisions with
            published prices.
          </p>
          <p>
            Operators can register equipment privately and decide which planners may see its
            operating limits. Public participation requires separate consent. A delivered schedule
            is a recommendation. Alken sends no bids or equipment commands.
          </p>
          <div className="actions">
            <a href={network} className="btn">
              Inspect the network
            </a>
            <a className="btn secondary" href={docs}>
              Read the docs
            </a>
          </div>
        </div>
        <img className="intro-image" src="/videos/energy.jpg" alt="" />
      </main>
      <Footer />
    </>
  );
}
