/** Nederlandse teksten: profiles. Same keys and placeholders as `../en/profiles.ts`. */
import type { Translation } from '../types.ts';
import type { profiles as en } from '../en/profiles.ts';

export const profiles = {
  'profiles.name.relaxed': 'Rustig',
  'profiles.name.brisk': 'Vlot',
  'profiles.name.running': 'Hardlopen',
  'profiles.name.sprint': 'Sprint',
  'profiles.chips.legend': 'Profiel',

  'profiles.field.flatPace': 'Tempo op vlak terrein',
  'profiles.field.flatPaceHelp': 'Wandelen ongeveer 1,3, hardlopen 3,2, sprinten 4,5.',
  'profiles.field.stairUp': 'Trap op (verticaal)',
  'profiles.field.stairUpHelp': 'Meters hoogte per seconde als je een trap op gaat.',
  'profiles.field.stairDown': 'Trap af (verticaal)',
  'profiles.field.stairDownHelp': 'Meters hoogte per seconde als je een trap af gaat.',
  'profiles.field.alight': 'Uitstappen',
  'profiles.field.alightHelp': 'Van het moment dat de trein stilstaat tot je op het perron staat.',
  'profiles.field.reserve': 'Je reserve',
  'profiles.field.reserveHelp':
    'Je eigen marge, bovenop de tijd waarin de vervoerder de deuren al sluit.',
  'profiles.field.withUnit': '{label} ({unit})',
  'profiles.error.range': '{field} moet tussen {min} en {max} {unit} liggen.',
  'profiles.error.escalator': 'Snelheid op de roltrap moet tussen {min} en {max} m/s liggen.',
  'profiles.error.floor': 'Minimale kans moet tussen {min} en {max} % liggen, of uit staan.',

  'profiles.title': 'Profielen',
  'profiles.intro':
    'Startwaarden; Sprinter leert van de uitkomsten die je vastlegt. Je profielen staan met je account op je Sprinter-server, dus ze gaan mee naar een andere telefoon. Zoekopdrachten gebruiken {profile}.',
  'profiles.loading': 'Je profielen laden…',
  'profiles.loadFailed': 'Je profielen konden niet worden geladen: dit zijn de standaardwaarden.',
  'profiles.editLegend': 'Profiel om aan te passen',
  'profiles.use': '{profile} gebruiken bij zoeken',
  'profiles.escalators': 'Roltrappen',
  'profiles.escalator.stand': 'Stilstaan',
  'profiles.escalator.walk': 'Op/af lopen',
  'profiles.escalator.run': 'Op/af rennen',
  'profiles.escalatorSpeed': 'Je eigen snelheid bovenop die van de roltrap (m/s)',
  'profiles.floorOn': 'Verberg gokken waarvan de bekende kans onder een minimum ligt',
  'profiles.floor': 'Minimale kans (%)',
  'profiles.whistle':
    'Houd je aan het fluitsignaal van NS (niet meer instappen in de laatste {s} s voor vertrek)',
  'profiles.whistleHelp':
    'Uit: Sprinter kan een overstap voorstellen die alleen lukt als je na het fluitsignaal instapt, altijd met een waarschuwing. Officiële opties en terugvalopties houden zich er altijd aan.',
  'profiles.doorsClose': 'Deuren sluiten: {list}.',
  'profiles.doorLead': '{mode} {s} s',
  'profiles.mode.rail': 'Trein',
  'profiles.mode.metro': 'Metro',
  'profiles.mode.tram': 'Tram',
  'profiles.mode.bus': 'Bus',
  'profiles.mode.ferry': 'Veerboot',
  'profiles.saved': '{profile} opgeslagen op je Sprinter-server.',
  'profiles.notSaved': 'Niet opgeslagen: {error}',
  'profiles.notReset': 'Niet teruggezet: {error}',
  'profiles.save': '{profile} opslaan',
  'profiles.reset': 'Terugzetten naar standaardwaarden',
} as const satisfies Translation<typeof en>;
