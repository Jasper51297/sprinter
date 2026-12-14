// The language choice in Settings (applies at once, kept on the phone, Automatic follows the
// device), and History, Profiles and Settings drawn in Dutch.
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { calibrationPendingText } from '../engine/http.ts';
import { DEFAULT_PROFILES, profileLabel, profileName } from '../domain/profiles.ts';
import { getLocale, setLanguageChoice } from '../i18n/index.ts';
import { freshStore, renderApp } from '../test/helpers.tsx';
import { LEARNED_CALIBRATION, memoryOutcomes } from '../test/server.ts';
import type { Store } from '../storage/db.ts';

describe('the language in Settings', () => {
  it('switches the app to Dutch at once, keeps the choice, and Automatic follows the device', async () => {
    const user = userEvent.setup();
    const { store } = await renderApp({ hash: '#/settings' });
    await screen.findByRole('heading', { name: 'Settings' });
    const auto = screen.getByRole('radio', { name: 'Automatic (English)' });
    expect(auto).toBeChecked();

    await user.click(screen.getByRole('radio', { name: 'Nederlands' }));
    expect(await screen.findByRole('heading', { name: 'Instellingen' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Taal' })).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Nederlands' })).toBeChecked();
    expect(screen.getByText('Nederlands')).toHaveAttribute('lang', 'nl');
    expect(screen.getByRole('link', { name: 'Zoeken' })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe('nl');
    await waitFor(async () => expect(await store.get('language')).toBe('nl'));

    await user.click(screen.getByRole('radio', { name: 'Automatisch (English)' }));
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Search' })).toBeInTheDocument();
    expect(getLocale()).toBe('en');
    await waitFor(async () => expect(await store.get('language')).toBe('auto'));
  });

  it('still changes the language when the phone cannot keep the choice', async () => {
    const user = userEvent.setup();
    const base = await freshStore();
    const store: Store = {
      ...base,
      set: (key, value) =>
        key === 'language' ? Promise.reject(new Error('quota')) : base.set(key, value),
    };
    await renderApp({ hash: '#/settings', store });
    await user.click(await screen.findByRole('radio', { name: 'English' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Language changed, but this phone could not keep the choice',
    );
    expect(screen.getByRole('radio', { name: 'English' })).toBeChecked();
  });

  it('draws the learning section in Dutch', async () => {
    setLanguageChoice('nl');
    const outcomes = memoryOutcomes([], LEARNED_CALIBRATION);
    await renderApp({ hash: '#/settings', outcomes });
    expect(await screen.findByRole('heading', { name: 'Leren van je uitkomsten' })).toBeVisible();
    expect(
      await screen.findByText(
        'Aan: zoekopdrachten gebruiken wat er geleerd is uit 12 van je 13 uitkomsten (12 uitkomsten na veroudering).',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Hardlopen: ×0,92 (8 % sneller dan het model), uit 12 uitkomsten'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('checkbox', { name: 'Plan met wat er van mijn uitkomsten geleerd is' }),
    ).toBeChecked();
    expect(calibrationPendingText()).toMatch(/^Je Sprinter-server/);
  });
});

describe('History and Profiles in Dutch', () => {
  it('History says what was learned in Dutch', async () => {
    setLanguageChoice('nl');
    const outcomes = memoryOutcomes([], LEARNED_CALIBRATION);
    await renderApp({ hash: '#/history', outcomes });
    expect(await screen.findByRole('heading', { name: 'Geschiedenis' })).toBeVisible();
    const summary = await screen.findByRole('region', {
      name: 'Waar je sneller bent dan het model',
    });
    expect(
      await within(summary).findByText(
        /Zoekopdrachten gebruiken wat je server leerde uit 12 uitkomsten/,
      ),
    ).toBeInTheDocument();
    const rotterdam = within(summary)
      .getByRole('heading', { name: 'Rotterdam Centraal' })
      .closest('li')!;
    expect(
      within(rotterdam).getAllByText(
        '8 s sneller dan het model (mediaan van 5 met genoteerde seconden)',
      ),
    ).toHaveLength(2);
    expect(within(rotterdam).getByText('spoor 6 → spoor 14')).toBeInTheDocument();
    expect(
      within(rotterdam).getByText(
        'Geleerde correctie: −6 s in de spits op werkdagen (uit 6,8 uitkomsten)',
      ),
    ).toBeInTheDocument();
    expect(
      within(rotterdam).getAllByText('9 uitkomsten: 6 ruim gehaald, 2 net gehaald, 1 gemist'),
    ).toHaveLength(2); // the station and its one pair
    expect(screen.getByRole('heading', { name: 'Je uitkomsten' })).toBeInTheDocument();
    expect(await screen.findByText(/Nog niets vastgelegd/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'JSON exporteren' })).toBeInTheDocument();
  });

  it('Profiles names the default profiles and its fields in Dutch', async () => {
    setLanguageChoice('nl');
    await renderApp({ hash: '#/profiles' });
    expect(await screen.findByRole('heading', { name: 'Profielen' })).toBeVisible();
    const edit = screen.getByRole('group', { name: 'Profiel om aan te passen' });
    for (const name of ['Rustig', 'Vlot', 'Hardlopen', 'Sprint']) {
      expect(within(edit).getByRole('radio', { name })).toBeInTheDocument();
    }
    expect(
      await screen.findByRole('spinbutton', { name: /Tempo op vlak terrein \(m\/s\)/ }),
    ).toHaveValue(3.2);
    expect(screen.getByRole('button', { name: 'Hardlopen opslaan' })).toBeInTheDocument();
    expect(
      screen.getByRole('checkbox', {
        name: 'Houd je aan het fluitsignaal van NS (niet meer instappen in de laatste 20 s voor vertrek)',
      }),
    ).not.toBeChecked();
  });

  it('a profile label the server stores differently is shown as it is', () => {
    setLanguageChoice('nl');
    expect(profileLabel(DEFAULT_PROFILES.running)).toBe('Hardlopen');
    expect(profileLabel({ id: 'running', label: 'Mijn ren' })).toBe('Mijn ren');
    setLanguageChoice('en');
    expect(profileLabel(DEFAULT_PROFILES.running)).toBe('Running');
    expect(profileName('relaxed')).toBe('Relaxed');
  });
});
