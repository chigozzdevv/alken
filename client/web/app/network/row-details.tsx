import { useState } from 'react';
import { ChevronDown } from 'lucide-react';

export function RowDetails({ name }: { name: string }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <button
      aria-expanded={expanded}
      aria-label={'Details for ' + name}
      onClick={() => setExpanded(!expanded)}
    >
      <ChevronDown size={16} />
    </button>
  );
}
