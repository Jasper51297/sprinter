/**
 * Favourite journeys (decision D25): rename, reorder and remove them. The list is stored with
 * the account on the server; each change sends the whole ordered list
 * (`PUT /api/favourites`), and a refused change leaves the list as it was, with the reason.
 * Favourites are added from the search screen.
 */
import { FAVOURITE_LIMITS, type Favourite, type FavouriteView } from '@sprinter/contracts';
import { useState } from 'react';
import { favouriteName, journeyName } from '../components/Favourites.tsx';
import { failureText } from '../engine/http.ts';
import { t } from '../i18n/index.ts';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

/**
 * Characters the server refuses in a name: control and format characters (a zero-width joiner
 * among them), unassigned and private-use code points, and the invisible fillers.
 */
const HIDDEN = /[\p{Cc}\p{Cf}\p{Cn}\p{Co}\u115F\u1160\u2800\u3164\uFFA0]/u;

/** More than two combining marks in a row (the server refuses them). */
const STACKED = /\p{M}{3,}/u;

/**
 * A name the server is expected to accept: empty (no name), or at most 40 characters counted as
 * Unicode code points (as the server counts them), without spaces at either end or the
 * characters above, and no more than two combining marks in a row. A name the server still
 * refuses gets its 422 answer, said as "Not saved:".
 */
export function validName(name: string): boolean {
  return (
    name === '' ||
    ([...name].length <= FAVOURITE_LIMITS.labelMaxLength &&
      name.trim() === name &&
      !HIDDEN.test(name) &&
      !STACKED.test(name))
  );
}

const plain = (list: readonly FavouriteView[]): Favourite[] =>
  list.map(({ fromId, toId, label }) => ({ fromId, toId, label }));

function Row(props: {
  readonly favourite: FavouriteView;
  readonly index: number;
  readonly count: number;
  readonly busy: boolean;
  readonly onMove: (index: number, by: -1 | 1) => void;
  readonly onRemove: (index: number) => void;
  readonly onRename: (index: number, label: string | null) => void;
}) {
  const app = useApp();
  const { favourite: f, index } = props;
  const [draft, setDraft] = useState(f.label ?? '');
  const name = favouriteName(app.server.stations, f);
  const valid = validName(draft);
  const id = `fav-name-${index}`;
  return (
    <li className="item favourite-item">
      <strong className="favourite-name">{name}</strong>
      {f.label !== null && <span className="sub">{journeyName(app.server.stations, f)}</span>}
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (valid) {
            props.onRename(index, draft === '' ? null : draft);
          }
        }}
      >
        <label htmlFor={id}>{t('favourites.nameLabel')}</label>
        <input
          id={id}
          value={draft}
          aria-describedby={`${id}-hint`}
          aria-invalid={!valid}
          onChange={(e) => setDraft(e.target.value)}
        />
        <p className={valid ? 'sub' : 'error'} id={`${id}-hint`}>
          {valid
            ? t('favourites.nameHint', { max: FAVOURITE_LIMITS.labelMaxLength })
            : t('favourites.nameInvalid', { max: FAVOURITE_LIMITS.labelMaxLength })}
        </p>
        <div className="actions">
          <button
            type="submit"
            className="button subtle"
            disabled={props.busy || !valid || draft === (f.label ?? '')}
          >
            {t('favourites.saveName')}
          </button>
          <button
            type="button"
            className="button subtle"
            aria-label={t('favourites.up', { name })}
            disabled={props.busy || index === 0}
            onClick={() => props.onMove(index, -1)}
          >
            <span aria-hidden="true">↑</span>
          </button>
          <button
            type="button"
            className="button subtle"
            aria-label={t('favourites.down', { name })}
            disabled={props.busy || index === props.count - 1}
            onClick={() => props.onMove(index, 1)}
          >
            <span aria-hidden="true">↓</span>
          </button>
          <button
            type="button"
            className="button subtle"
            aria-label={t('favourites.remove', { name })}
            disabled={props.busy}
            onClick={() => props.onRemove(index)}
          >
            <span aria-hidden="true">✕</span>
          </button>
        </div>
      </form>
    </li>
  );
}

export function FavouritesScreen() {
  const app = useApp();
  const [busy, setBusy] = useState(false);
  /** The outcome of the latest change, written when drawn. */
  const [message, setMessage] = useState<{ text: () => string; problem: boolean } | null>(null);
  const list = app.favourites;

  const save = async (next: Favourite[]): Promise<void> => {
    setBusy(true);
    setMessage(null);
    try {
      await app.saveFavourites(next);
      setMessage({ text: () => t('favourites.changed'), problem: false });
    } catch (e) {
      setMessage({
        text: () => t('favourites.notSaved', { reason: failureText(e) }),
        problem: true,
      });
    } finally {
      setBusy(false);
    }
  };

  const move = (index: number, by: -1 | 1): void => {
    if (list === null) {
      return;
    }
    const next = plain(list);
    const [item] = next.splice(index, 1);
    if (item !== undefined) {
      next.splice(index + by, 0, item);
      void save(next);
    }
  };
  const remove = (index: number): void => {
    if (list !== null) {
      void save(plain(list).filter((_, i) => i !== index));
    }
  };
  const rename = (index: number, label: string | null): void => {
    if (list !== null) {
      void save(plain(list).map((f, i) => (i === index ? { ...f, label } : f)));
    }
  };

  return (
    <section className="screen favourites-screen" aria-labelledby="favourites-screen-title">
      <h2 id="favourites-screen-title">{t('favourites.title')}</h2>
      <p className="sub">{t('favourites.intro')}</p>
      {message !== null && (
        <p
          className={message.problem ? 'error' : 'sub'}
          role={message.problem ? 'alert' : 'status'}
        >
          {message.text()}
        </p>
      )}
      {list === null ? (
        <p role="status">{app.favouritesError ?? t('favourites.loading')}</p>
      ) : list.length === 0 ? (
        <p>{t('favourites.none')}</p>
      ) : (
        <ol className="item-list" aria-labelledby="favourites-screen-title">
          {list.map((f, i) => (
            <Row
              key={`${f.fromId}>${f.toId}>${f.label ?? ''}`}
              favourite={f}
              index={i}
              count={list.length}
              busy={busy}
              onMove={move}
              onRemove={remove}
              onRename={rename}
            />
          ))}
        </ol>
      )}
      <a className="button subtle" href={href({ name: 'search' })}>
        {t('favourites.back')}
      </a>
    </section>
  );
}
