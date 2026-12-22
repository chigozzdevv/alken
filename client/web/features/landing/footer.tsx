import { ArrowRight, ArrowUp, ArrowUpRight } from 'lucide-react';
import { docs, network } from '@/lib/catalog';
import { Logo } from './header';
import '@/styles/footer.css';

export function GetStarted() {
  return (
    <div className="closing-cta" id="get-started">
      <h2>Plan your next operating day.</h2>
      <p>Turn electricity price forecasts into schedules tailored to your assets.</p>
      <a className="btn white" href="/signup">
        Get started <ArrowRight size={17} aria-hidden />
      </a>
      <img src="/power-lines.svg" alt="" width="900" height="450" loading="lazy" />
    </div>
  );
}

export function Footer({ children }: { children?: React.ReactNode }) {
  const Heading = children ? 'h3' : 'h2';
  return (
    <footer className="foot closing">
      <div className="wrap">
        {children}
        <div className="foot-info">
          <div className="foot-directory">
            <Logo />
            <nav aria-label="Footer">
              <div>
                <Heading>Platform</Heading>
                <a href="/#markets">Markets</a>
                <a href="/#solutions">Solutions</a>
                <a href="/#how-it-works">How Alken works</a>
              </div>
              <div>
                <Heading>Network</Heading>
                <a href="/#performance">Performance</a>
                <a href={network}>Competition status</a>
                <a href={network + '#leaderboard'}>Leaderboard</a>
              </div>
              <div>
                <Heading>Resources</Heading>
                <a href="/about">About Alken</a>
                <a href="/#faq">FAQs</a>
                <a href={docs}>
                  Documentation <ArrowUpRight size={15} aria-hidden />
                </a>
              </div>
              <div>
                <Heading>Account</Heading>
                <a href="/login">Log in</a>
                <a href="/signup">Create account</a>
              </div>
            </nav>
          </div>
          <div className="foot-end">
            <small>© {new Date().getFullYear()} Alken</small>
            <a href="#main">
              Back to top <ArrowUp size={15} aria-hidden />
            </a>
          </div>
        </div>
      </div>
    </footer>
  );
}
