import { Box, Edge, Figure, Group, Label } from '@site/components/diagrams/kit';

export function SystemDiagram() {
  return (
    <Figure label="Alken components and the data between them" width={760} height={370}>
      <Box x={300} y={24} w={160} h={48} label="Bittensor chain" tone="accent" />
      <Box x={580} y={24} w={150} h={48} label="Assigned planner" />
      <Box x={30} y={160} w={150} h={48} label="Miners" />
      <Box x={300} y={160} w={160} h={48} label="Validators" />
      <Box x={580} y={160} w={150} h={48} label="Customer API" />
      <Box x={300} y={296} w={160} h={48} label="Market operators" />
      <Box x={580} y={296} w={150} h={48} label="Customers" />
      <Edge points={[[80, 160], [80, 40], [300, 40]]} label="commit" />
      <Edge
        points={[[300, 58], [130, 58], [130, 160]]}
        label="emission"
        at={[140, 112]}
        anchor="start"
        dashed
      />
      <Edge points={[[180, 184], [300, 184]]} label="reveal" />
      <Edge points={[[380, 160], [380, 72]]} label="receipts, weights" at={[390, 116]} anchor="start" />
      <Edge points={[[380, 296], [380, 208]]} label="prices, generation" at={[390, 252]} anchor="start" />
      <Edge points={[[460, 184], [580, 184]]} label="public results" />
      <Edge points={[[655, 72], [655, 160]]} label="private job" at={[665, 116]} anchor="start" both />
      <Edge points={[[635, 296], [635, 208]]} label="asset" at={[625, 252]} anchor="end" />
      <Edge points={[[675, 208], [675, 296]]} label="schedule" at={[685, 252]} anchor="start" />
    </Figure>
  );
}

const steps = [
  { x: 80, name: 'Scenarios', time: 'T − 24 h' },
  { x: 235, name: 'Commit', time: 'T', accent: true },
  { x: 375, name: 'Reveal', time: 'T + 30 min', accent: true },
  { x: 530, name: 'Inputs', time: 'checkpoint' },
  { x: 680, name: 'Score', time: 'once certified' },
];

export function RoundTimeline() {
  return (
    <Figure label="The five moments of a round" width={760} height={130}>
      <path
        d="M30 65 L735 65"
        stroke="currentColor"
        strokeWidth={1.25}
        markerEnd="url(#alken-arrow)"
      />
      <path d="M235 65 L375 65" strokeWidth={3} className="stroke-alken-green" />
      {steps.map((step) => (
        <g key={step.name}>
          <circle
            cx={step.x}
            cy={65}
            r={7}
            strokeWidth={1.5}
            className={
              step.accent
                ? 'fill-alken-green stroke-alken-green'
                : 'fill-fd-background stroke-fd-foreground/40'
            }
          />
          <Label x={step.x} y={36} text={step.time} />
          <Label x={step.x} y={96} text={step.name} size={13} strong />
        </g>
      ))}
    </Figure>
  );
}

export function ScoreScale() {
  const x0 = 110;
  const x1 = 650;
  const miner = x0 + 0.62 * (x1 - x0);
  return (
    <Figure label="A score measures the share of the gap between the baseline and the best schedule" width={760} height={130} maxWidth={680}>
      <path d={`M40 62 L${x0} 62`} strokeWidth={1.25} strokeDasharray="4 4" stroke="currentColor" />
      <rect x={x0} y={56} width={x1 - x0} height={12} rx={6} className="fill-fd-foreground/10" />
      <rect x={x0} y={56} width={miner - x0} height={12} rx={6} className="fill-alken-green" />
      {[
        { x: x0, top: '0', bottom: 'Baseline' },
        { x: miner, top: 'S', bottom: 'Miner' },
        { x: x1, top: '1', bottom: 'Best' },
      ].map((tick) => (
        <g key={tick.bottom}>
          <path d={`M${tick.x} 48 L${tick.x} 76`} strokeWidth={1.5} className="stroke-fd-foreground/60" />
          <Label x={tick.x} y={32} text={tick.top} size={13} strong />
          <Label x={tick.x} y={96} text={tick.bottom} size={13} />
        </g>
      ))}
    </Figure>
  );
}

const markets = [
  'ERCOT', 'CAISO', 'PJM', 'MISO', 'SPP', 'NYISO',
  'ISO-NE', 'IESO', 'NEM', 'WEM', 'GB',
];

export function DataPipeline() {
  return (
    <Figure label="Official market data flows through adapters and is verified against the settlement manifest before scoring" width={760} height={262}>
      <Group x={20} y={20} w={222} h={222} />
      {markets.map((market, i) => (
        <Box
          key={market}
          x={i < 6 ? 36 : 140}
          y={36 + (i % 6) * 33}
          w={88}
          h={26}
          label={market}
          size={11.5}
        />
      ))}
      <Box x={290} y={107} w={120} h={48} label="Adapters" />
      <Box x={446} y={107} w={150} h={48} label="Certified inputs" />
      <Box x={630} y={107} w={110} h={48} label="Scoring" tone="accent" />
      <Edge points={[[242, 131], [290, 131]]} />
      <Edge points={[[410, 131], [446, 131]]} />
      <Edge points={[[596, 131], [630, 131]]} />
    </Figure>
  );
}

export function AssetTemplates() {
  return (
    <Figure label="The three asset templates" width={760} height={190}>
      <Group x={10} y={10} w={200} h={170} label="Storage" />
      <Box x={26} y={82} w={66} h={40} label="Grid" />
      <Box x={122} y={82} w={72} h={40} label="Battery" tone="accent" />
      <Edge points={[[92, 102], [122, 102]]} both />

      <Group x={225} y={10} w={310} h={170} label="Producer" />
      <Box x={245} y={40} w={84} h={40} label="Plant" />
      <Box x={245} y={124} w={84} h={40} label="Battery" tone="accent" />
      <Box x={431} y={40} w={84} h={124} label="Grid" />
      <Edge points={[[329, 60], [431, 60]]} />
      <Edge points={[[329, 144], [431, 144]]} both />
      <Edge points={[[287, 80], [287, 124]]} />

      <Group x={550} y={10} w={200} h={170} label="Consumer" />
      <Box x={566} y={82} w={66} h={40} label="Grid" />
      <Box x={662} y={82} w={72} h={40} label="Load" tone="accent" />
      <Edge points={[[632, 102], [662, 102]]} />
    </Figure>
  );
}

export function Mechanisms() {
  const rounds = ['Day-ahead 1', 'Day-ahead 2', 'Real-time 1', 'Real-time 2'];
  return (
    <Figure label="Four daily rounds feed two incentive mechanisms" width={760} height={232}>
      {rounds.map((round, i) => (
        <Box key={round} x={20} y={20 + i * 52} w={140} h={38} label={round} size={12.5} />
      ))}
      <Edge points={[[160, 39], [205, 39], [205, 65]]} arrow={false} />
      <Edge points={[[160, 91], [205, 91], [205, 65]]} arrow={false} />
      <Edge points={[[205, 65], [250, 65]]} />
      <Edge points={[[160, 143], [205, 143], [205, 169]]} arrow={false} />
      <Edge points={[[160, 195], [205, 195], [205, 169]]} arrow={false} />
      <Edge points={[[205, 169], [250, 169]]} />
      <Box x={250} y={43} w={140} h={44} label="Mechanism 0" tone="accent" />
      <Box x={250} y={147} w={140} h={44} label="Mechanism 1" tone="accent" />
      <Box x={440} y={43} w={110} h={44} label="Yuma" />
      <Box x={440} y={147} w={110} h={44} label="Yuma" />
      <Edge points={[[390, 65], [440, 65]]} />
      <Edge points={[[390, 169], [440, 169]]} />
      <Box x={620} y={95} w={120} h={44} label="Miners" />
      <Edge points={[[550, 65], [590, 65], [590, 109], [620, 109]]} label="50%" at={[570, 55]} />
      <Edge points={[[550, 169], [590, 169], [590, 125], [620, 125]]} label="50%" at={[570, 187]} />
    </Figure>
  );
}

const lanes = [
  { x: 110, name: 'Miner' },
  { x: 380, name: 'Chain' },
  { x: 650, name: 'Validator' },
];

export function CommitReveal() {
  return (
    <Figure label="Commit and reveal between a miner, the chain and a validator" width={760} height={262}>
      {lanes.map((lane) => (
        <g key={lane.name}>
          <path
            d={`M${lane.x} 54 L${lane.x} 248`}
            strokeWidth={1}
            strokeDasharray="3 4"
            className="stroke-fd-foreground/20"
          />
          <Box x={lane.x - 60} y={16} w={120} h={38} label={lane.name} tone={lane.name === 'Chain' ? 'accent' : 'default'} />
        </g>
      ))}
      <Edge points={[[110, 86], [380, 86]]} label="hash" />
      <path d="M30 122 L730 122" strokeWidth={1.25} strokeDasharray="6 4" className="stroke-alken-green" />
      <Label x={34} y={110} text="deadline" anchor="start" />
      <Edge points={[[110, 158], [650, 158]]} label="bundle + salt" at={[245, 147]} />
      <Edge points={[[380, 194], [650, 194]]} label="hash" />
      <Edge points={[[650, 230], [380, 230]]} label="quorum receipt" />
    </Figure>
  );
}
