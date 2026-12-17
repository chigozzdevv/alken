import { Minus, Plus } from 'lucide-react';
import '@/styles/faq.css';

const questions = [
  {
    question: 'What is Alken?',
    answer:
      'Alken turns electricity price forecasts into a daily schedule for your equipment. For a battery, that means knowing when to charge, discharge or hold its current charge.',
  },
  {
    question: 'How accurate are Alken’s forecasts?',
    answer: (
      <>
        Accuracy varies by market and day. Alken doesn’t publish a single price accuracy score. In{' '}
        <a href="#performance">Network performance</a>, you can see how often the forecast miner’s
        schedule beat a historical baseline at published prices.
      </>
    ),
  },
  {
    question: 'Which electricity markets does Alken support?',
    answer: (
      <>
        Alken covers CAISO and MISO in the United States, IESO in Ontario, GB in Great Britain, and
        NEM and WEM in Australia. See <a href="#markets">market coverage</a> for the pricing
        locations.
      </>
    ),
  },
  {
    question: 'Can I test Alken with historical market prices?',
    answer:
      'Yes. Open Test a schedule in your dashboard, choose an asset and select a day with archived prices. You can compare the results without sending a request to miners.',
  },
  {
    question: 'Does Alken control my equipment?',
    answer:
      'No. You decide whether to follow the schedule. Alken sends no commands to your equipment and places no bids on your behalf.',
  },
  {
    question: 'Is my operational data private?',
    answer:
      'Assets are private by default. For private schedules, you choose which planners can see your operating limits. Entering a public competition requires separate consent to publish your equipment details, starting state, submissions and scores for that day.',
  },
  {
    question: 'How does Bittensor power Alken?',
    answer:
      'Alken runs a scheduling competition on the Bittensor testnet. Miners submit schedules before prices are published. Validators then score each schedule against actual prices and use those scores to set reward weights.',
  },
];

export function Faq() {
  return (
    <section id="faq" className="faq" aria-labelledby="faq-title">
      <div className="wrap">
        <h2 id="faq-title">Frequently asked questions</h2>
        <div className="faq-list">
          {questions.map(({ question, answer }, index) => (
            <details key={question} name="faq" open={index === 0}>
              <summary>
                {question}
                <Plus size={22} strokeWidth={1.6} aria-hidden />
                <Minus size={22} strokeWidth={1.6} aria-hidden />
              </summary>
              <p>{answer}</p>
            </details>
          ))}
        </div>
      </div>
    </section>
  );
}
