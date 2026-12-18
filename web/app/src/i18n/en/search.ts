/** English texts: the search screen and the station picker. Keys start with 'search.'. */
export const search = {
  'search.title': 'Plan a journey',
  'search.engine.noData':
    'Your Sprinter server has no timetable yet. Its worker builds one when it first starts.',
  'search.engine.loading':
    'Your Sprinter server is loading its timetable; a search may take a little longer.',
  'search.engine.warmingUp':
    'Your Sprinter server is starting its routing engine; a search may take longer.',
  'search.engine.failed': 'Your Sprinter server could not load its timetable. Check the server.',
  'search.chooseBoth': 'Choose both stations.',
  'search.sameStation': 'From and to are the same station.',
  'search.outsideNow':
    'The timetable on your server covers {range} only. Its worker builds a new one every night: check the server.',
  'search.outsideChosen':
    'The timetable on your server covers {range}. Choose a departure on one of those days.',
  'search.loadingStations': 'Loading stations from your Sprinter server…',
  'search.mode.label': 'Leave or arrive',
  'search.mode.leave': 'Leave at',
  'search.mode.arrive': 'Arrive by',
  'search.day': 'Day',
  'search.location.use': 'Use my location',
  'search.location.locating': 'Finding the nearest stop…',
  'search.location.found': 'Nearest station: {station}, {distance} away.',
  'search.location.foundStop': 'Nearest stop: {station}, {distance} away.',
  'search.location.useStation': 'Use the nearest train station: {station}, {distance} away',
  'search.location.noStation': 'Sprinter knows no station near your location.',
  'search.location.denied':
    "Sprinter may not use your location. Allow it in your browser's settings, or type a station.",
  'search.location.unavailable':
    'Your location is not available right now. Type a station instead.',
  'search.location.unsupported': 'This browser cannot give your location. Type a station instead.',
  'search.location.private':
    'Your location stays on this phone: only the station goes to your Sprinter server.',
  'search.distance.m': '{n} m',
  'search.distance.km': '{km} km',
  'search.notCovered': '(no timetable)',
  'search.timeMissing':
    'That time does not exist in Amsterdam: the clocks go forward an hour that night. Choose another.',
  'search.from': 'From',
  'search.to': 'To',
  'search.swap': 'Swap from and to',
  'search.when': 'When',
  'search.now': 'Now',
  'search.hour': 'Hour',
  'search.minute': 'Minute',
  'search.coverage': 'Timetable on your server: {range}.',
  'search.go': 'Search',
  'search.searching': 'Searching…',
  'search.slow': 'Searching with buses can take a few seconds.',
  'search.station.placeholder': 'Station name or code',
  'search.station.matches': 'Stations for ‘{field}’',
  'search.station.recent': 'Recent stations',
  'search.station.count': { one: '{count} station found', other: '{count} stations found' },
} as const;
