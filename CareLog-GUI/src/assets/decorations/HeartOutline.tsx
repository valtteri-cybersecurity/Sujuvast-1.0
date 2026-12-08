import heartGoldUrl from '../branding/heart-gold.png';

interface HeartOutlineProps {
  className?: string;
}

export function HeartOutline({ className = '' }: HeartOutlineProps) {
  return (
    <img
      className={className}
      src={heartGoldUrl}
      alt=""
      aria-hidden="true"
      decoding="async"
    />
  );
}
