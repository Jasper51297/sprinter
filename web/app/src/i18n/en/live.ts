/**
 * English texts: live. Keys start with 'live.'. Live mode (`screens/LiveScreen.tsx`), its
 * verdict and reasons (`domain/live.ts`), the polling messages (`live/poller.ts`) and the
 * re-estimate's retries (`live/reestimate.ts`).
 */
export const live = {
  // The verdict, shown huge; the values in domain/live.ts stay GO / TIGHT / NO-GO / STALE.
  'live.verdict.go': 'GO',
  'live.verdict.tight': 'TIGHT',
  'live.verdict.nogo': 'NO-GO',
  'live.verdict.stale': 'STALE',

  // The screen.
  'live.title': 'Live: change at {station}',
  'live.reestimateFailed': 'New platform, but no new estimate: {problem}',
  'live.reestimatePending': 'New platform, no new estimate yet: {problem} {retry}',
  'live.searchAgainFailed': 'Search again failed: {error}',
  'live.searchAgain': 'Search again',
  'live.searching': 'Searching…',
  'live.doorsCloseIn': 'Doors close in',
  'live.platformChanged': 'Platform (CHANGED)',
  'live.platformLive': 'Platform (live)',
  'live.platformPlanned': 'Platform (planned)',
  'live.fallbackTitle': 'Fallback',
  'live.ifYouMissIt': 'If you miss it: {fallback}',
  'live.noFallback': 'No fallback computed for this change.',
  'live.nextTrain': 'Next train',
  'live.fallbackAt': '{trains} at {time}',
  'live.fallbackArriving': '{train}, arriving {arrival}',
  'live.fallbackCost': '{text} ({cost})',
  'live.timeOnTime': '{time} (on time)',
  'live.timeDelay': '{time} ({delay})',
  'live.times': 'Arrives {arrival} · departs {departure}',
  'live.slack': 'Slack: {s} s',
  'live.noDataYet': 'No live data yet.',
  'live.dataAge': 'Live data {age} s old.',
  'live.screenOn': 'Screen kept on.',
  'live.screenUnsupported': 'This browser cannot keep the screen on.',
  'live.screenMayTurnOff': 'Screen may turn off.',
  'live.exit': 'Exit live mode',

  // Why the verdict is what it is (domain/live.ts).
  'live.reason.noTrainNumbers':
    'No live data exists for these rides (tram, metro, bus or no train number).',
  'live.reason.waiting': 'Waiting for live data…',
  'live.reason.missingTrain': 'No live data for train {train}.',
  'live.reason.stale': 'Live data is {age} s old (more than {limit} s).',
  'live.reason.noStop': 'Train {train} lists no stop at {station}.',
  'live.reason.cancelled': '{train} is cancelled at {station}.',
  'live.reason.noCall': '{train} does not call at {station}.',
  'live.reason.boardingClosed': 'Boarding has closed for the onward train.',
  'live.reason.leaving': 'The onward train is leaving now.',
  'live.reason.oneSideNoLive':
    'One side has no live data (tram, metro or bus): planned times used.',
  'live.reason.platformNoTime': 'Platform changed to {code}; not enough time even before.',
  'live.reason.platformReestimating': 'Platform changed to {code}: re-estimating the walk…',
  'live.reason.platformNoEstimate': 'Platform changed to {code}: no estimate for the new walk.',
  'live.reason.short': "Not enough time: {s} s short by Sprinter's estimate.",
  'live.reason.platformRedone': 'Platform changed to {code} (estimate redone).',
  'live.reason.onlySpare': "Only {s} s to spare by Sprinter's estimate.",
  'live.reason.spareNotLive': '{s} s to spare, but not all of it is live.',
  'live.reason.spare': "{s} s to spare by Sprinter's estimate.",
  // Beside the verdict: why the chance is unknown whatever the live data says.
  'live.warning.levelCrossing':
    "This walk crosses train tracks at a level crossing: the barriers may close for the train you're running to. Chance unknown.",
  'live.warning.busTimeApproximate':
    "The bus's time at this stop is an estimate: it may leave early. Chance unknown.",

  // Polling /api/live (live/poller.ts).
  'live.poll.signedOut': 'You are signed out: sign in again to get live data.',
  'live.poll.accountChanged': 'Another tab changed the account this browser is signed in with.',
  'live.poll.refused': 'The server refused live data for this session.',
  'live.poll.rateLimited':
    'Live data is busy for your account (it shares the NS calls with others); showing the last known data and asking again in a moment.',
  'live.poll.offline': 'No connection to your Sprinter server.',
  'live.poll.server': 'The server had a problem; retrying.',
  'live.poll.badResponse': 'The server sent something unexpected; retrying.',

  // The re-estimate's next try (live/reestimate.ts).
  'live.retryOnline': 'Trying again when the phone is back online.',
  'live.retryIn': 'Trying again in {s} s.',
} as const;
