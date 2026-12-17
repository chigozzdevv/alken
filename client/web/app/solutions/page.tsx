import { Header } from '@/features/landing/header';
import { Footer } from '@/features/landing/footer';
import { Solutions } from '@/features/landing/solutions';
import { audiences } from '@/lib/catalog';
import '@/styles/landing.css';

export const metadata = {
  title: 'Solutions',
  description:
    'Explore 24-hour electricity schedules for batteries, renewable plants and flexible loads alongside published market prices.',
};

export default function SolutionsPage() {
  return (
    <>
      <Header />
      <main id="main" className="solutions-page">
        <Solutions standalone />
      </main>
      <Footer>
        <div className="operators">
          <div className="operators-intro">
            <h2>Who uses Alken?</h2>
            <a className="btn white" href="/signup">
              Get started
            </a>
          </div>
          <dl>
            {audiences.map(({ name, text }) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
        </div>
      </Footer>
    </>
  );
}
