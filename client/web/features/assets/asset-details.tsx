export function AssetDetails({ values }: { values: Record<string, unknown> }) {
  return (
    <dl className="details">
      {Object.entries(values).map(([key, value]) => (
        <div key={key}>
          <dt>{key.replaceAll('_', ' ')}</dt>
          <dd>
            {typeof value === 'object' && value ? (
              <AssetDetails values={value as Record<string, unknown>} />
            ) : (
              String(value)
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}
