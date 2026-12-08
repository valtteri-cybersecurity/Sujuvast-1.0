import lilyOpenLeftUrl from '../assets/flowers/lily-open-left.webp';
import lilyOpenRightUrl from '../assets/flowers/lily-open-right.webp';
import lilyWithBudsUrl from '../assets/flowers/lily-with-buds.webp';

type LilyVariant =
  | 'desktop-left'
  | 'desktop-right'
  | 'login-top-left'
  | 'login-bottom-right'
  | 'sidebar-bottom'
  | 'mobile-bottom-left'
  | 'mobile-bottom-right'
  | 'mobile-welcome'
  | 'mobile-header';

const lilySources: Record<LilyVariant, string> = {
  'desktop-left': lilyOpenLeftUrl,
  'desktop-right': lilyOpenRightUrl,
  'login-top-left': lilyWithBudsUrl,
  'login-bottom-right': lilyWithBudsUrl,
  'sidebar-bottom': lilyWithBudsUrl,
  'mobile-bottom-left': lilyWithBudsUrl,
  'mobile-bottom-right': lilyWithBudsUrl,
  'mobile-welcome': lilyWithBudsUrl,
  'mobile-header': lilyWithBudsUrl,
};

interface LilyDecorationProps {
  variant: LilyVariant;
  mobileVariant?: LilyVariant;
  className?: string;
  label?: string;
}

export function LilyDecoration({ variant, mobileVariant, className = '', label }: LilyDecorationProps) {
  let alternativeText = '';
  let role: 'img' | undefined;
  let ariaHidden: boolean | undefined = true;
  if (label) {
    alternativeText = label;
    role = 'img';
    ariaHidden = undefined;
  }

  let mobileSource = null;
  if (mobileVariant) {
    mobileSource = <source media="(max-width: 1023px)" srcSet={lilySources[mobileVariant]} />;
  }

  return (
    <picture className={`lily ${className}`.trim()}>
      {mobileSource}
      <img
        className="lily__image"
        src={lilySources[variant]}
        alt={alternativeText}
        role={role}
        aria-hidden={ariaHidden}
        decoding="async"
      />
    </picture>
  );
}
