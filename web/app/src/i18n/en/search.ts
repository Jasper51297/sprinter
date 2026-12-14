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
  'search.station.placeholder': 'Station name or code',
  'search.station.matches': 'Stations matching for {field}',
  'search.station.recent': 'Recent stations',
  'search.station.count': { one: '{count} station found', other: '{count} stations found' },
} as const;
