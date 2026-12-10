import { utilityNavigationItems } from '../navigation/navigationConfig';
import type { NavigationItem } from '../types/navigation';

interface TopBarProps {
  onNavigate: (item: NavigationItem) => void;
}

/** The shared actions at the top right of every page on a wide screen. */
export function TopBar({ onNavigate }: TopBarProps) {
  return (
    <div className="app-topbar">
      <div className="utility-bar" aria-label="Pikatoiminnot">
        {utilityNavigationItems.map((item) => {
          const Icon = item.icon;
          const isTextAction = item.id === 'search' || item.id === 'help';
          const classes = ['utility-bar__action'];
          if (!isTextAction) {
            classes.push('utility-bar__action--icon');
          }

          return (
            <button
              type="button"
              className={classes.join(' ')}
              key={item.id}
              onClick={() => onNavigate(item)}
              aria-label={item.label}
            >
              <Icon aria-hidden="true" />
              {isTextAction && <span>{item.label}</span>}
            </button>
          );
        })}
      </div>
    </div>
  );
}
