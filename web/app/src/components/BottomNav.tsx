/** Main navigation, at the bottom where your thumb is. */
import { href, type Route } from '../routes.ts';

const ITEMS: readonly { route: Route; label: string; match: readonly Route['name'][] }[] = [
  { route: { name: 'search' }, label: 'Search', match: ['search'] },
  { route: { name: 'results' }, label: 'Results', match: ['results', 'itinerary', 'transfer'] },
  { route: { name: 'history' }, label: 'History', match: ['history'] },
  { route: { name: 'profiles' }, label: 'Profiles', match: ['profiles'] },
  { route: { name: 'settings' }, label: 'Settings', match: ['settings'] },
];

export function BottomNav(props: { readonly current: Route }) {
  return (
    <nav className="bottom-nav" aria-label="Main">
      <ul>
        {ITEMS.map((item) => (
          <li key={item.label}>
            <a
              href={href(item.route)}
              aria-current={item.match.includes(props.current.name) ? 'page' : undefined}
            >
              {item.label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
