/** Nederlandse teksten: intro. Same keys and placeholders as `../en/intro.ts`. */
import type { Translation } from '../types.ts';
import type { intro as en } from '../en/intro.ts';

export const intro = {
  'intro.title': 'Welkom bij Sprinter',
  'intro.step': 'Stap {n} van {total}',
  'intro.skip': 'Overslaan',
  'intro.back': 'Terug',
  'intro.next': 'Volgende',
  'intro.done': 'Klaar',
  'intro.reopen': 'Introductie opnieuw bekijken',

  'intro.bet.title': 'Een gok, geen belofte',
  'intro.bet.text':
    'Sprinter laat de krappe overstappen zien die officiële planners weglaten. Elke overstap is een gok, met:',
  'intro.bet.slack':
    'Speling: de seconden die je over hebt, volgens Sprinters schatting van je looptijd.',
  'intro.bet.chance':
    'Kans: hoe waarschijnlijk het is dat je hem haalt, of ‘Kans onbekend’ als Sprinter dat niet kan zeggen.',
  'intro.bet.fallback': 'Terugvaloptie: de trein die je neemt als je hem mist, en wat dat je kost.',
  'intro.bet.honest':
    'Sprinter belooft nooit dat je een overstap haalt. De cijfers zijn schattingen van Sprinter zelf, geen NS-informatie.',

  'intro.live.title': 'Live-modus bij de overstap',
  'intro.live.text':
    'Bij de overstap leest live-modus de actuele treingegevens en toont één groot woord: {go} als je tijd genoeg hebt, {tight} als het krap is, {nogo} als je hem niet haalt, met de trein die je dan neemt.',
  'intro.live.open':
    'Je opent het bij een krappe overstap met de knop ‘Live-modus’. Het scherm blijft aan zolang live-modus open is.',

  'intro.profile.title': 'Hoe snel ben jij?',
  'intro.profile.text':
    'Kies het profiel dat het best past bij hoe jij je tussen perrons verplaatst. Je kunt het altijd wijzigen op het zoekscherm, en tempo en marges aanpassen onder Profielen.',
} as const satisfies Translation<typeof en>;
