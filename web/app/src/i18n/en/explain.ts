/**
 * English texts: what a chance depends on (risk drivers) and what an estimate assumes, written
 * from the server's codes and parameters (`domain/explain.ts`). Keys start with 'explain.'.
 */
export const explain = {
  // Where the delay history comes from (DelayLevel), most specific first.
  'explain.level.seriesStationBucket': 'this train series at this station {when}',
  'explain.level.stationBucket': 'this station {when}',
  'explain.when.weekdayPeak': 'on weekdays at peak hours',
  'explain.when.weekdayOffpeak': 'on weekdays outside peak hours',
  'explain.when.weekend': 'at weekends',
  'explain.when.unknown': 'at this time of day',
  'explain.level.station': 'this station',
  'explain.level.global': 'all stations',
  // Where a metro, tram or bus line's delay history comes from (LineDelayLevel).
  'explain.lineLevel.lineStopBucket': 'this line at this stop {when}',
  'explain.lineLevel.lineStop': 'this line at this stop',
  'explain.lineLevel.lineBucket': 'this line {when}',
  'explain.lineLevel.line': 'all stops of this line',
  // Where the walking path comes from (GeometrySource).
  'explain.geometry.osm': 'station map from OpenStreetMap',
  'explain.geometry.osmManual': 'station map from OpenStreetMap, checked by hand',
  'explain.geometry.heuristic': 'estimated station layout',

  // Risk drivers (Risk.drivers[].code).
  'explain.driver.inboundDelayHistory': {
    one: 'inbound arrival delay (history: {level}, {count} arrival)',
    other: 'inbound arrival delay (history: {level}, {count} arrivals)',
  },
  'explain.driver.inboundDelayLineHistory': {
    one: 'inbound arrival delay (history of {level}: {count} recorded arrival in an 8-week period)',
    other:
      'inbound arrival delay (history of {level}: {count} recorded arrivals in an 8-week period)',
  },
  'explain.driver.inboundDelayRealtime':
    'the vehicle you arrive on is running {delay} late (live data)',
  'explain.driver.modelUncertainty': 'transfer time ± {sigma} ({geometry})',
  'explain.driver.heuristicNoOutcomes':
    'estimated station layout and no logged outcomes for this platform pair',
  'explain.driver.heuristicFewOutcomes':
    'estimated station layout and fewer than one logged outcome for this platform pair once older ones count less',
  'explain.driver.noDelayModel': 'no delay model loaded',
  'explain.driver.noDelayMetro': 'no delay history for metro yet',
  'explain.driver.noDelayTram': 'no delay history for tram yet',
  'explain.driver.noDelayBus': 'no delay history for bus yet',
  'explain.driver.noDelayOtherMode': 'no delay history for {mode} yet',
  'explain.driver.noDelayEntry': 'no usable delay history for this train and station',
  'explain.driver.platformNotConfirmed': 'platforms not yet confirmed by live data',
  'explain.driver.platformChangeLikely':
    '{percent}% of arrivals here use another platform than planned',
  'explain.driver.liftRequired': 'the only path needs a lift; waiting for lifts is not modelled',
  'explain.driver.officialChangeNotAllowed':
    'NS rules do not allow this change (change rule type 3)',
  'explain.driver.onwardMayWait': 'official timed connection: the onward train may wait',
  'explain.driver.realtimeStale': 'live data is {age} old',
  'explain.driver.officialOnlyDesignated':
    'allowed by an NS-designated connection, but your profile needs {needed} for the {available} available',
  'explain.driver.officialOnlyDesignatedNoPath':
    'allowed by an NS-designated connection; your profile has no walking path here',
  'explain.driver.officialOnlyChangeTime':
    "meets NS's change time ({official}), but your profile needs {needed} for the {available} available",
  'explain.driver.officialOnlyChangeTimeNoPath':
    "meets NS's change time ({official}); your profile has no walking path here",
  'explain.driver.positionUnvalidated':
    "the train's position {source} is not yet validated against where trains stop, so the chance is not estimated",
  'explain.driver.busTimeApproximate':
    "the bus's time at this stop is an estimate: it may leave early, so the chance is not estimated",
  'explain.driver.levelCrossing':
    "this walk crosses train tracks at a level crossing: the barriers may close for the train you're running to",
  'explain.driver.estimateShort': 'your estimate needs {short} more than the time available',
  'explain.driver.boardsAfterWhistle':
    'boarding {into} into the last {lead} before departure: the operator does not allow it and the doors may already be closing',

  // Assumptions of a transfer estimate (TransferEstimate.assumptions[].code).
  'explain.assumption.bestDoor':
    "assumes you are at the best door (the train's position along the platform is unknown)",
  'explain.assumption.coach':
    'assumes you ride in coach {coach} of {coaches}, counted from the front{unit}, and leave by its door nearest the path; {source}',
  'explain.assumption.onwardDoor':
    'assumes you board the onward train at its door nearest the path{unit}; {source}',
  'explain.coach.unit': ' (unit {unit} of {units})',
  'explain.coach.onwardUnit': ' of unit {unit} of {units}, which your next change needs',
  'explain.coach.onwardCoach': ' of coach {coach}, which your next change needs',
  'explain.coach.sourceNs': "the train's position is from NS",
  'explain.coach.fromNs': 'from NS',
  'explain.coach.fromStopBoards': 'from the stop boards (OpenStreetMap)',
  'explain.coach.sourceStopBoards':
    "the train's position is estimated from the stop boards (OpenStreetMap)",
  'explain.assumption.heuristicGeometry':
    'estimated station layout: no station map for this platform pair',
  'explain.assumption.lift': 'uses a lift: no path with stairs or escalators exists',
  'explain.assumption.gates':
    'includes {seconds} to check out and in at the ticket gates or card readers (a change between train, metro, tram or bus)',
  'explain.assumption.learnedSpeed':
    'includes a correction learned from your logged outcomes: speed ×{factor} (from {outcomes})',
  'explain.assumption.learnedSpeedAndPair':
    'includes a correction learned from your logged outcomes: speed ×{factor} (from {outcomes}); this platform pair {when} {correction} (from {pairOutcomes})',
  'explain.assumption.calibrationWait':
    'includes {wait} of waiting until {time}: your logged walk here is quicker from then (counted in the correction)',
  'explain.assumption.officialDesignated':
    'official NS-designated connection: allowed as long as the onward train has not left (change rule type 0)',
  'explain.assumption.officialTimed':
    'official timed connection: the onward train may wait (change rule type 1)',
  'explain.assumption.officialMinimum':
    'official minimum change time: {seconds} (change rule type 2)',
  'explain.assumption.officialStationTime':
    'official NS-style change time: {seconds} (NS standard change time at {station})',
  'explain.assumption.officialDefaultForMode':
    'official NS-style change time: {seconds} (the default for {mode} without an official station time)',
  'explain.assumption.officialDefaultBetweenModes':
    'official NS-style change time: {seconds} (a change between {fromMode} and {toMode})',
  'explain.assumption.officialRelaxedFloor':
    "no official change time here: {seconds} is Sprinter's walking estimate for a relaxed walker, not an NS time (longer than the {default} default)",
} as const;
