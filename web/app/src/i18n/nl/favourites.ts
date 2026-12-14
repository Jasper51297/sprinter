/** Nederlandse teksten: favourites. Same keys and placeholders as `../en/favourites.ts`. */
import type { Translation } from '../types.ts';
import type { favourites as en } from '../en/favourites.ts';

export const favourites = {
  'favourites.title': 'Favorieten',
  'favourites.edit': 'Favorieten bewerken',
  'favourites.journey': '{from} → {to}',
  'favourites.unavailable': '(nu niet in de dienstregeling)',
  'favourites.loadFailed': 'Favorieten niet geladen: {reason}',
  'favourites.add': 'Toevoegen aan favorieten',
  'favourites.isFavourite': 'Deze reis staat in je favorieten.',
  'favourites.saved': 'Toegevoegd aan je favorieten.',
  'favourites.notSaved': 'Niet bewaard: {reason}',
  'favourites.full':
    'Je hebt {max} favorieten, het maximum voor een account: verwijder er eerst een.',
  'favourites.intro':
    'Je favoriete reizen, bewaard bij je account op je Sprinter-server. Op het zoekscherm zoekt één tik een reis, met vertrek nu.',
  'favourites.none':
    'Nog geen favorieten. Kies twee stations op het zoekscherm en tik op ‘Toevoegen aan favorieten’.',
  'favourites.loading': 'Je favorieten laden…',
  'favourites.nameLabel': 'Naam (niet verplicht)',
  'favourites.nameHint': 'Hooguit {max} tekens. Zonder naam zie je de reis.',
  'favourites.nameInvalid':
    'Een naam heeft hooguit {max} tekens en geen spaties aan het begin of eind.',
  'favourites.saveName': 'Naam bewaren',
  'favourites.up': '{name} omhoog',
  'favourites.down': '{name} omlaag',
  'favourites.remove': '{name} verwijderen',
  'favourites.changed': 'Bewaard.',
  'favourites.back': 'Terug naar zoeken',
} as const satisfies Translation<typeof en>;
