/** Main navigation, at the bottom where your thumb is. */
import { t } from '../i18n/index.ts';
import { href, type Route } from '../routes.ts';

const ITEMS = [
  { route: { name: 'search' }, label: 'nav.search', match: ['search', 'favourites'] },
  { route: { name: 'results' }, label: 'nav.results', match: ['results', 'itinerary', 'transfer'] },
  { route: { name: 'history' }, label: 'nav.history', match: ['history'] },
  { route: { name: 'profiles' }, label: 'nav.profiles', match: ['profiles'] },
  { route: { name: 'settings' }, label: 'nav.settings', match: ['settings'] },
] as const satisfies readonly { route: Route; label: string; match: readonly Route['name'][] }[];

export function BottomNav(props: { readonly current: Route }) {
  return (
    <nav className="bottom-nav" aria-label={t('nav.label')}>
      <ul>
        {ITEMS.map((item) => (
          <li key={item.label}>
            <a
              href={href(item.route)}
              aria-current={
                (item.match as readonly Route['name'][]).includes(props.current.name)
                  ? 'page'
                  : undefined
              }
            >
              {t(item.label)}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
