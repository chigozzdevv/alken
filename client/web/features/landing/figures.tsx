export function Figures() {
  return (
    <dl className="figures" data-moment="counter-rolls">
      {[
        [4, 'Rounds each day'],
        [54, 'Scheduled scenarios per day'],
        [3, 'Asset types'],
        [2, 'Competition mechanisms'],
      ].map(([count, title]) => (
        <div key={title}>
          <dt>{title}</dt>
          <dd data-count>{count}</dd>
        </div>
      ))}
    </dl>
  );
}
