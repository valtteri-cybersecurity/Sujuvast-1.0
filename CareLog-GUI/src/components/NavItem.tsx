import type { NavigationItem } from '../types/navigation';

interface NavItemProps {
  item: NavigationItem;
  active?: boolean;
  variant?: 'public' | 'authenticated' | 'drawer';
  onSelect: (item: NavigationItem) => void;
}

export function NavItem({ item, active = false, variant = 'authenticated', onSelect }: NavItemProps) {
  const Icon = item.icon;
  const classes = ['nav-item', `nav-item--${variant}`];
  if (active) {
    classes.push('nav-item--active');
  }
  let ariaCurrent: 'page' | undefined;
  if (active) {
    ariaCurrent = 'page';
  }

  return (
    <button
      type="button"
      className={classes.join(' ')}
      onClick={() => onSelect(item)}
      aria-current={ariaCurrent}
    >
      <Icon className="nav-item__icon" aria-hidden="true" />
      <span>{item.label}</span>
    </button>
  );
}
