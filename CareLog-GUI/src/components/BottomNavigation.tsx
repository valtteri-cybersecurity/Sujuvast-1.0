// Primary actions of the compact layout, fixed to the bottom of the screen.
import type { NavigationItem } from '../types/navigation';
import { bottomNavigationItems } from '../navigation/navigationConfig';

interface BottomNavigationProps {
  activeItemId: string;
  onNavigate: (item: NavigationItem) => void;
}

export function BottomNavigation({ activeItemId, onNavigate }: BottomNavigationProps) {
  return (
    <nav className="bottom-nav" aria-label="Alanavigaatio">
      <ul className="bottom-nav__list">
        {bottomNavigationItems.map((item) => {
          const Icon = item.icon;
          let ariaCurrent: 'page' | undefined;
          if (item.id === activeItemId) {
            ariaCurrent = 'page';
          }
          return (
            <li key={item.id}>
              <button
                type="button"
                className="bottom-nav__item"
                aria-label={item.label}
                aria-current={ariaCurrent}
                onClick={() => onNavigate(item)}
              >
                <Icon aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
