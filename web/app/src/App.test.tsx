import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { renderApp } from './test/helpers.tsx';

async function search(user: ReturnType<typeof userEvent.setup>, from: string, to: string) {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard(from);
  await user.click(screen.getByRole('button', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard(to);
  await user.click(screen.getByRole('button', { name: /Amsterdam Centraal/ }));
  await user.click(screen.getByRole('button', { name: 'Search' }));
}

describe('search → results → transfer → outcome', () => {
  it('shows demo data, searches and separates official options from bets', async () => {
    const user = userEvent.setup();
    await renderApp();
    expect(await screen.findByText('Demo data')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Running' })).toBeChecked(); // default (M10)
    // The numbers below are the demo engine's answers for the Brisk profile.
    await user.click(screen.getByRole('radio', { name: 'Brisk' }));
    await search(user, 'schied', 'asd');

    const official = await screen.findByRole('region', { name: 'Official-style options' });
    expect(within(official).getAllByRole('link')).toHaveLength(4);
    expect(within(official).queryByText(/Sprinter estimate/)).toBeNull();

    const bets = screen.getByRole('region', { name: 'Sprinter bets' });
    const cards = within(bets).getAllByRole('article');
    expect(cards).toHaveLength(4);
    // Every bet carries the label; ranked by expected saving, unknown chance last (M3).
    for (const card of cards) {
      expect(within(card).getByText('Sprinter estimate — not NS information')).toBeInTheDocument();
    }
    expect(within(cards[0]!).getByText('Saves 9 min if you make it')).toBeInTheDocument();
    expect(within(cards[0]!).getByText(/^Free bet/)).toBeInTheDocument();
    // Brisk without the whistle (M11 default): 96 %, not 91 %.
    expect(within(cards[0]!).getByText('96 % chance (high)')).toBeInTheDocument();
    expect(within(cards[2]!).getByText('+22 min vs official option')).toBeInTheDocument();
    expect(within(cards[2]!).queryByText(/^Free bet/)).toBeNull();
    expect(within(cards[3]!).getByText('Chance unknown')).toBeInTheDocument();
    expect(within(cards[3]!).getByText('Unknown (chance unknown)')).toBeInTheDocument();
    expect(within(cards[3]!).queryByText(/\d+ % chance/)).toBeNull();
  });

  it('opens the transfer detail with safety flags, the breakdown and assumptions', async () => {
    const user = userEvent.setup();
    await renderApp();
    // The breakdown numbers below are for the Brisk profile.
    await user.click(await screen.findByRole('radio', { name: 'Brisk' }));
    await search(user, 'schied', 'asd');
    const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
    await user.click(within(bets).getAllByRole('link')[1]!);
    await user.click(await screen.findByRole('link', { name: 'Transfer details' }));

    expect(
      await screen.findByRole('heading', { name: 'Change at Utrecht Centraal' }),
    ).toBeVisible();
    expect(screen.getByText('platform 11a → platform 5a')).toBeInTheDocument();
    const safety = screen.getByRole('region', { name: 'Safety warning' });
    expect(within(safety).getByText('Often crowded')).toBeInTheDocument();
    expect(within(safety).getByText('Narrow platform')).toBeInTheDocument();

    const table = screen.getByRole('table');
    for (const row of [
      'Getting off the train',
      'Along the platforms (best door)',
      'Walking/running',
      'Stairs, escalators, lifts',
      'Ticket gates (train ↔ metro)',
      'Doors close before departure',
      'Your reserve',
      'Learned correction',
    ]) {
      expect(
        within(table).getByRole('rowheader', { name: new RegExp(row.replace(/[()]/g, '.')) }),
      ).toBeInTheDocument();
    }
    // Brisk without the whistle (M11 default): 103 s − 20 s.
    expect(within(table).getByRole('row', { name: /Total you need 83 s/ })).toBeInTheDocument();
    expect(screen.getByText(/does not respect the whistle/)).toBeInTheDocument();
    expect(screen.getByText(/Escalator up to platform 5a/)).toBeInTheDocument();
    expect(screen.getByText(/Assumes you are at the best door/)).toBeInTheDocument();
    expect(screen.getByText('1.0 m/s (3.6 km/h)')).toBeInTheDocument();
  });

  it('logs an outcome in two taps, adds seconds, and shows it in history', async () => {
    const user = userEvent.setup();
    const { store } = await renderApp();
    await search(user, 'schied', 'asd');
    const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
    await user.click(within(bets).getAllByRole('link')[0]!);
    await user.click(await screen.findByRole('link', { name: 'Transfer details' }));

    await user.click(await screen.findByRole('button', { name: 'Log outcome' })); // tap 1
    await user.click(screen.getByRole('button', { name: 'Just made it' })); // tap 2
    expect(await screen.findByText('Logged: Just made it.')).toBeInTheDocument();
    expect(await store.listOutcomes()).toHaveLength(1);

    await user.type(screen.getByLabelText('Seconds to spare? (optional)'), '4');
    await user.click(screen.getByRole('button', { name: 'Save seconds' }));
    await waitFor(async () => expect((await store.listOutcomes())[0]?.record.spare_s).toBe(4));

    await user.click(screen.getByRole('link', { name: 'History' }));
    expect(await screen.findByText('Just made it (4 s)')).toBeInTheDocument();
    expect(screen.getByText(/Utrecht Centraal: platform 18 → platform 19/)).toBeInTheDocument();

    const created: Blob[] = [];
    URL.createObjectURL = vi.fn((b: Blob) => {
      created.push(b);
      return 'blob:test';
    });
    URL.revokeObjectURL = vi.fn();
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    await user.click(screen.getByRole('button', { name: 'Export JSON' }));
    expect(click).toHaveBeenCalled();
    const exported = JSON.parse(await created[0]!.text());
    expect(exported.format_version).toBe(1);
    expect(exported.records[0].outcome).toBe('just');
    expect(exported.records[0].spare_s).toBe(4);
    click.mockRestore();
  });

  it('undo removes a logged outcome', async () => {
    const user = userEvent.setup();
    const { store } = await renderApp();
    await search(user, 'schied', 'asd');
    const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
    await user.click(within(bets).getAllByRole('link')[0]!);
    await user.click(await screen.findByRole('link', { name: 'Transfer details' }));
    await user.click(await screen.findByRole('button', { name: 'Log outcome' }));
    await user.click(screen.getByRole('button', { name: 'Missed it' }));
    expect(screen.getByLabelText('Missed by how many seconds? (optional)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Outcome removed.')).toBeInTheDocument();
    expect(await store.listOutcomes()).toHaveLength(0);
  });

  it('refuses a search without two different stations', async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByRole('button', { name: 'Search' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Choose both stations.');
  });

  it('hides bets the relaxed profile cannot make', async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByRole('radio', { name: 'Relaxed' }));
    await search(user, 'schied', 'asd');
    const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
    expect(within(bets).getAllByRole('article')).toHaveLength(1);
  });
});
