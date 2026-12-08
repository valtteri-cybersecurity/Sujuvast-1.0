import goldSwoopUrl from './gold-swoop.webp';

interface GoldSwoopProps {
  className?: string;
}

export function GoldSwoop({ className = '' }: GoldSwoopProps) {
  return (
    <img
      className={className}
      src={goldSwoopUrl}
      alt=""
      aria-hidden="true"
      decoding="async"
    />
  );
}
