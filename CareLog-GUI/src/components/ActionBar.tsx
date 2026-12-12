import type { ReactNode, Ref } from 'react';

interface ActionBarProps {
  children: ReactNode;
  ref?: Ref<HTMLDivElement>;
}

/**
 * The actions at the end of a form, centred. On a wide screen each button has the shared action
 * width; on a phone it takes the whole width of the content.
 */
export function ActionBar({ children, ref }: ActionBarProps) {
  return (
    <div className="action-bar" ref={ref}>
      {children}
    </div>
  );
}
