/** English texts: intro (the first-run walkthrough). Keys start with 'intro.'. */
export const intro = {
  'intro.title': 'Welcome to Sprinter',
  'intro.step': 'Step {n} of {total}',
  'intro.skip': 'Skip',
  'intro.back': 'Back',
  'intro.next': 'Next',
  'intro.done': 'Done',
  'intro.reopen': 'Show the introduction again',

  'intro.bet.title': 'A bet, not a promise',
  'intro.bet.text':
    'Sprinter shows the tight connections official planners leave out. Each one is a bet, with:',
  'intro.bet.slack': 'Slack: the seconds you have to spare, by Sprinter’s estimate of your walk.',
  'intro.bet.chance':
    'Chance: how likely you are to make it, or “Chance unknown” when Sprinter cannot say.',
  'intro.bet.fallback': 'Fallback: the train you take if you miss it, and what that costs you.',
  'intro.bet.honest':
    'Sprinter never promises a connection. Its numbers are its own estimates, not NS information.',

  'intro.live.title': 'Live mode at the change',
  'intro.live.text':
    'At the change, live mode reads live train data and shows one big word: {go} when you have time, {tight} when it is close, {nogo} when you will not make it, with the train to take instead.',
  'intro.live.open':
    'Open it from a tight change with “Live mode”. It keeps the screen on while it is open.',

  'intro.profile.title': 'How fast are you?',
  'intro.profile.text':
    'Pick the profile closest to how you move between platforms. You can change it any time on the search screen, and tune its pace and margins under Profiles.',
} as const;
