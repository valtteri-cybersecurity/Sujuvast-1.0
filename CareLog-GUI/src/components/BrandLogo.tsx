import burgundyLogoUrl from '../assets/branding/sujuvast-logo-burgundy.png';
import goldLogoUrl from '../assets/branding/sujuvast-logo-gold.png';
import { GoldSwoop } from '../assets/decorations/GoldSwoop';
import { HeartOutline } from '../assets/decorations/HeartOutline';

interface BrandLogoProps {
  variant?: 'gold' | 'burgundy';
  className?: string;
}

export function BrandLogo({ variant = 'gold', className = '' }: BrandLogoProps) {
  const classes = ['brand-logo', `brand-logo--${variant}`];
  if (className) {
    classes.push(className);
  }

  let logoUrl = goldLogoUrl;
  if (variant === 'burgundy') {
    logoUrl = burgundyLogoUrl;
  }

  return (
    <div className={classes.join(' ')} role="img" aria-label="Sujuvast">
      <img className="brand-logo__img" src={logoUrl} alt="" aria-hidden="true" decoding="async" />
      <span className="brand-logo__asset-layers" hidden aria-hidden="true">
        <HeartOutline className="brand-logo__heart" />
        <GoldSwoop className="brand-logo__swoop" />
      </span>
    </div>
  );
}
