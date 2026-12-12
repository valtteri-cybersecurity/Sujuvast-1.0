import type { KeyboardEvent, ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

export interface TabItem {
  id: string;
  label: string;
  icon: LucideIcon;
}

interface TabsProps {
  /** The id prefix of the tabs and their panels, for example client. */
  idPrefix: string;
  label: string;
  tabs: TabItem[];
  selectedId: string;
  onSelect: (id: string) => void;
}

function tabId(idPrefix: string, id: string): string {
  return `${idPrefix}-tab-${id}`;
}

function tabPanelId(idPrefix: string, id: string): string {
  return `${idPrefix}-panel-${id}`;
}

/**
 * A tab list with roving focus: only the chosen tab is in the Tab order, the arrow keys, Home
 * and End move between the tabs and choose the focused one.
 */
export function Tabs({ idPrefix, label, tabs, selectedId, onSelect }: TabsProps) {
  function focusTab(index: number) {
    const tab = tabs[index];
    onSelect(tab.id);
    const element = document.getElementById(tabId(idPrefix, tab.id));
    element?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    let current = 0;
    for (let index = 0; index < tabs.length; index += 1) {
      if (tabs[index].id === selectedId) {
        current = index;
      }
    }
    let next = -1;
    if (event.key === 'ArrowRight') {
      next = (current + 1) % tabs.length;
    } else if (event.key === 'ArrowLeft') {
      next = (current - 1 + tabs.length) % tabs.length;
    } else if (event.key === 'Home') {
      next = 0;
    } else if (event.key === 'End') {
      next = tabs.length - 1;
    }
    if (next >= 0) {
      event.preventDefault();
      focusTab(next);
    }
  }

  return (
    <div className="directory-tabs" role="tablist" aria-label={label} onKeyDown={handleKeyDown}>
      {tabs.map((tab) => {
        const Icon = tab.icon;
        const isSelected = tab.id === selectedId;
        let tabIndex = -1;
        if (isSelected) {
          tabIndex = 0;
        }
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={tabId(idPrefix, tab.id)}
            className="directory-tabs__tab"
            aria-selected={isSelected}
            aria-controls={tabPanelId(idPrefix, tab.id)}
            tabIndex={tabIndex}
            onClick={() => onSelect(tab.id)}
          >
            <Icon aria-hidden="true" />
            <span>{tab.label}</span>
          </button>
        );
      })}
    </div>
  );
}

interface TabPanelProps {
  idPrefix: string;
  id: string;
  selectedId: string;
  /**
   * True while the tabs are not shown, for example on a compact record page. The panel stays the
   * same element, so its content is kept, but it is no longer named as a tab panel.
   */
  withoutTabs?: boolean;
  children: ReactNode;
}

/** The content of one tab, named by its tab and shown while the tab is chosen. */
export function TabPanel({ idPrefix, id, selectedId, withoutTabs = false, children }: TabPanelProps) {
  let role: string | undefined = 'tabpanel';
  let labelledBy: string | undefined = tabId(idPrefix, id);
  let tabIndex: number | undefined = 0;
  if (withoutTabs) {
    role = undefined;
    labelledBy = undefined;
    tabIndex = undefined;
  }
  return (
    <div
      className="directory-tabs__panel"
      role={role}
      id={tabPanelId(idPrefix, id)}
      aria-labelledby={labelledBy}
      tabIndex={tabIndex}
      hidden={id !== selectedId}
    >
      {children}
    </div>
  );
}
