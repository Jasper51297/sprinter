import { fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { AppEngine } from '../engine/api.ts';
import { createFakeEngine } from '../engine/fake-engine.ts';
import { amsterdamToEpoch } from '../domain/time.ts';
import { renderApp, T0 } from '../test/helpers.tsx';

/** The demo engine, but reporting a five-day timetable (Fri 11 – Tue 15 Dec 2026). */
function fiveDayEngine(): AppEngine {
  const fake = createFakeEngine(T0);
  return {
    ...fake,
    status: async () => {
      const s = await fake.status();
      return {
        ...s,
        timetable: {
          ...s.timetable,
          serviceDates: ['20261211', '20261212', '20261213', '20261214', '20261215'],
        },
      };
    },
  };
}

async function pickStations(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard('schied');
  await user.click(screen.getByRole('button', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard('asd');
  await user.click(screen.getByRole('button', { name: /Amsterdam Centraal/ }));
}

describe('timetable coverage on the search screen', () => {
  it('shows the covered days and bounds the date picker', async () => {
    const user = userEvent.setup();
    await renderApp({ engine: fiveDayEngine() });
    expect(
      await screen.findByText('Timetable on this phone: Fri 11 Dec – Tue 15 Dec.'),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Leave at…' }));
    const picker = screen.getByLabelText(/Departure/);
    expect(picker).toHaveAttribute('min', '2026-12-11T00:00');
    expect(picker).toHaveAttribute('max', '2026-12-15T23:59');
  });

  it('refuses a departure on a day the phone has no timetable for', async () => {
    const user = userEvent.setup();
    await renderApp({ engine: fiveDayEngine() });
    await pickStations(user);
    await user.click(screen.getByRole('radio', { name: 'Leave at…' }));
    fireEvent.change(screen.getByLabelText(/Departure/), { target: { value: '2026-12-16T08:00' } });
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The timetable on this phone covers Fri 11 Dec – Tue 15 Dec. Choose a departure on one of those days.',
    );
  });

  it('says the timetable has run out when "leave now" is past it', async () => {
    const user = userEvent.setup();
    await renderApp({ engine: fiveDayEngine(), now: () => amsterdamToEpoch(2026, 12, 20, 9, 0) });
    await pickStations(user);
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'covers Fri 11 Dec – Tue 15 Dec only. Open Sprinter with a connection to download a new one.',
    );
  });

  it('puts no limit on demo data', async () => {
    await renderApp();
    await screen.findByLabelText('From');
    expect(screen.queryByText(/Timetable on this phone/)).toBeNull();
  });
});
