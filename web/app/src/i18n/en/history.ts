/** English texts: history. Keys start with 'history.'. Also what was learned (calibration) and
 * the outcome log (Log outcome, the outcomes an earlier app version left on the phone). */
export const history = {
  // Outcomes (domain/outcome.ts, components/OutcomeLogger.tsx).
  'history.outcome.room': 'Room to spare',
  'history.outcome.just': 'Just made it',
  'history.outcome.missed': 'Missed it',
  'history.log.button': 'Log outcome',
  'history.log.group': 'How did the transfer go?',
  'history.log.cannot': 'This transfer could not be logged.',
  'history.log.notLogged': 'Not logged: {error}',
  'history.log.logged': 'Logged: {outcome}.',
  'history.log.wholeSeconds': 'Enter whole seconds, up to {max}.',
  'history.log.secondsNotSaved': 'Seconds not saved: {error}',
  'history.log.secondsCleared': 'Seconds cleared.',
  'history.log.secondsSaved': 'Saved: {s} s.',
  'history.log.notRemoved': 'Not removed: {error}',
  'history.log.removed': 'Outcome removed.',
  'history.log.missedBy': 'Missed by how many seconds? (optional)',
  'history.log.spare': 'Seconds to spare? (optional)',
  'history.log.saveSeconds': 'Save seconds',
  'history.log.undo': 'Undo',
  'history.gone': 'This outcome is no longer on your Sprinter server.',

  // What was learned, in plain words (domain/calibration.ts).
  'history.bucket.weekdayPeak': 'weekday peak',
  'history.bucket.weekdayOffpeak': 'weekday off-peak',
  'history.bucket.weekend': 'weekend',
  'history.outcomes': { one: '{count} outcome', other: '{count} outcomes' },
  'history.speed.asModel': '×{factor} (as the model)',
  'history.speed.faster': '×{factor} ({percent} % faster than the model)',
  'history.speed.slower': '×{factor} ({percent} % slower than the model)',
  'history.speed.line': '{who}: {speed}, from {outcomes}',
  'history.speed.shared': 'Shared factor',
  'history.versus.none': 'no seconds noted, so no comparison with the model',
  'history.versus.faster': '{s} s faster than the model (median of {timed} with seconds noted)',
  'history.versus.slower': '{s} s slower than the model (median of {timed} with seconds noted)',
  'history.versus.even': 'about as fast as the model (median of {timed} with seconds noted)',
  'history.tally': {
    one: '{count} outcome: {room} room to spare, {just} just made it, {missed} missed',
    other: '{count} outcomes: {room} room to spare, {just} just made it, {missed} missed',
  },
  'history.correction': '{signed} s on {bucket} (from {outcomes})',
  'history.platform.code': 'platform {code}',
  'history.platform.metro': 'metro platform',
  'history.platform.tram': 'tram stop',
  'history.platform.tramCode': 'stop {code}',
  'history.platform.bus': 'bus stop',
  'history.platform.busCode': 'stop {code}',
  'history.platform.unknown': 'platform ?',
  'history.platform.gone': 'platform ? ({id})',
  'history.learned.none': 'none for this transfer',
  'history.learned.note': 'learned from your outcomes: {parts}',
  'history.learned.speed': 'speed ×{factor} from {outcomes}',
  'history.learned.pair': 'this pair {signed} s from {outcomes}',
  'history.leftOut.beforeReset': {
    one: 'Not used for learning: {count} outcome logged before the reset.',
    other: 'Not used for learning: {count} outcomes logged before the reset.',
  },
  'history.leftOut.noProfileEstimate': {
    one: "Not used for learning: {count} outcome logged without your profile's estimate.",
    other: "Not used for learning: {count} outcomes logged without your profile's estimate.",
  },
  'history.leftOut.noEstimateForNewPlatform': {
    one: 'Not used for learning: {count} outcome where the train moved to another platform and no estimate for the new one was recorded.',
    other:
      'Not used for learning: {count} outcomes where the train moved to another platform and no estimate for the new one was recorded.',
  },
  'history.leftOut.platformUnknown': {
    one: 'Not used for learning: {count} outcome where live data named a platform the current timetable does not know.',
    other:
      'Not used for learning: {count} outcomes where live data named a platform the current timetable does not know.',
  },
  'history.leftOut.implausible': {
    one: 'Not used for learning: {count} outcome that would mean a walk under 0 s or over 10 minutes.',
    other:
      'Not used for learning: {count} outcomes that would mean a walk under 0 s or over 10 minutes.',
  },
  'history.refused':
    'What was learned did not pass its checks, so searches use the model as it is.',
  'history.pending.updates': '{pending} This updates by itself.',
  'history.pending.lookAgain': '{pending} Look again in a minute.',

  // The History screen.
  'history.title': 'History',
  'history.intro': 'Your logged transfers, stored on your Sprinter server.',
  'history.loading': 'Loading…',
  'history.learning.off': 'Learning is off (Settings): searches use the model as it is.',
  'history.learning.nothing': 'Nothing learned yet: searches use the model as it is.',
  'history.learning.inUse': 'Searches use what your server learned from {outcomes}.',
  'history.beat.title': 'Where you beat the model',
  'history.beat.error': 'The summary could not be loaded: {error}',
  'history.beat.intro':
    "Your time on your feet (getting off to the doors) against the model's, from the outcomes where you noted seconds.",
  'history.beat.updating': 'Your server is learning from your latest changes.',
  'history.beat.none': 'No outcomes yet.',
  'history.beat.correction': 'Learned correction: {value}',
  'history.beat.noneYet': 'none yet',
  'history.list.title': 'Your outcomes',
  'history.list.empty': 'Nothing logged yet. Use “Log outcome” after a transfer.',
  'history.list.spare': '({s} s)',
  'history.list.slack': 'predicted slack {s} s',
  'history.list.newest': {
    one: 'Showing your newest {count} outcome.',
    other: 'Showing your newest {count} outcomes.',
  },
  'history.list.older': 'Show older outcomes',
  'history.list.olderFailed': 'Older outcomes not loaded: {error}',
  'history.export': 'Export JSON',
  'history.import': 'Import JSON',
  'history.exported': { one: 'Exported {count} record.', other: 'Exported {count} records.' },
  'history.notExported': 'Not exported: {error}',
  'history.imported': { one: 'Imported {count} record.', other: 'Imported {count} records.' },
  'history.importSkipped': {
    one: '{count} was already on your server.',
    other: '{count} were already on your server.',
  },
  'history.notImported': 'Not imported: {error}',
  'history.importTooLarge':
    'Not imported: the file is larger than {mib} MiB, the most your server accepts.',
  'history.importNotJson': 'Not imported: the file is not JSON.',

  // Outcomes an earlier app version left on this phone (domain/legacy-outcomes.ts).
  'history.legacy.group': 'Outcomes on this phone',
  'history.legacy.offer': {
    one: "This phone holds {count} outcome logged by an earlier version of Sprinter, before accounts. It may be someone else's. Nothing is sent unless you choose to.",
    other:
      "This phone holds {count} outcomes logged by an earlier version of Sprinter, before accounts. They may be someone else's. Nothing is sent unless you choose to.",
  },
  'history.legacy.add': 'Add them to {name}',
  'history.legacy.thisAccount': 'this account',
  'history.legacy.moved': {
    one: 'Moved {count} outcome logged on this phone by an earlier version of Sprinter to your server.',
    other:
      'Moved {count} outcomes logged on this phone by an earlier version of Sprinter to your server.',
  },
  'history.legacy.notUploaded':
    'Outcomes logged on this phone by an earlier version of Sprinter are not uploaded yet: {problem} Sprinter tries again when it next reaches your server.',
  'history.legacy.notAllUploaded':
    'Outcomes logged on this phone by an earlier version of Sprinter are not all uploaded yet: {problem} Sprinter tries again when it next reaches your server.',
  'history.legacy.readFailed': 'Sprinter could not read the outcomes on this phone.',
  'history.legacy.kept': {
    one: '{count} outcome logged on this phone by an earlier version of Sprinter cannot be uploaded: your server does not accept its format (outcomes logged on demo data, for example). It stays on this phone until you delete it.',
    other:
      '{count} outcomes logged on this phone by an earlier version of Sprinter cannot be uploaded: your server does not accept their format (outcomes logged on demo data, for example). They stay on this phone until you delete them.',
  },
  'history.legacy.download': 'Download them',
  'history.legacy.delete': 'Delete them from this phone',
} as const;
