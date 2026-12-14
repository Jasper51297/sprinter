/** Nederlandse teksten: privacy. Same keys and placeholders as `../en/privacy.ts`. */
import type { Translation } from '../types.ts';
import type { privacy as en } from '../en/privacy.ts';

export const privacy = {
  'privacy.title': 'Privacyverklaring',
  'privacy.backToSettings': 'Terug naar Instellingen',
  'privacy.days': { one: '{count} dag', other: '{count} dagen' },
  'privacy.periodServer': 'de termijn die deze server instelt',
  'privacy.someTime': 'enige tijd',
  'privacy.afterPeriod': 'na de termijn die deze server instelt',

  'privacy.who.title': 'Wie is verantwoordelijk',
  'privacy.who.text':
    'Deze Sprinter-server wordt beheerd door {name}. Voor vragen over je gegevens neem je contact op via {contact}. Sprinter is niet gemaakt door NS of een andere vervoerder, en wordt ook niet door hen beheerd.',

  'privacy.stored.title': 'Wat er bij je account wordt bewaard',
  'privacy.stored.account':
    'Je gebruikersnaam, een willekeurige account-id, je rol, wanneer je het account aanmaakte en met deze verklaring akkoord ging, en de laatste dag dat je Sprinter gebruikte (alleen de dag, niet de tijd).',
  'privacy.stored.passkeys':
    'Je toegangssleutels: hun publieke sleutel, de naam die je ze gaf, wanneer ze zijn toegevoegd en voor het laatst gebruikt, en of ze worden gesynchroniseerd. De privésleutel verlaat je apparaat nooit.',
  'privacy.stored.sessions':
    'Je sessies: een hash van het geheim van elke sessie, en wanneer de sessie begon, voor het laatst werd gebruikt en afloopt. Het geheim zelf is een cookie in je browser die de app niet kan lezen.',
  'privacy.stored.codes': 'Je herstelcodes, alleen als hashes.',
  'privacy.stored.profiles':
    'Je vier mobiliteitsprofielen, het profiel waarmee je zoekt, en je leerinstelling.',
  'privacy.stored.favourites':
    'Je favoriete reizen (hun van- en naar-station, in jouw volgorde, met de namen die je ze geeft), en of je de introductie hebt gezien.',
  'privacy.stored.outcomes':
    'De uitkomsten die je vastlegt: welke overstap je maakte, op welk station en tussen welke sporen, tussen welke treinen, op welke dag en hoe laat, hoe het ging, de seconden die je opgeeft, en wat Sprinter voorspelde.',
  'privacy.stored.audit':
    'Auditregels over je account (wanneer, en welk account er wat mee deed, bijvoorbeeld een beheerder die het uitschakelde), met willekeurige id’s, nooit reizen.',
  'privacy.stored.learning':
    'Wat Sprinter van je uitkomsten leert (je tempo, correcties per paar sporen) wordt in het geheugen van de server uitgerekend en alleen gebruikt voor je eigen zoekopdrachten.',

  'privacy.notStored.title': 'Wat er niet wordt bewaard',
  'privacy.notStored.journeys':
    'De reizen die je zoekt: de server plant ze en vergeet ze zodra hij heeft geantwoord. Ze worden nooit gelogd.',
  'privacy.notStored.personal':
    'Geen e-mailadres, echte naam, telefoonnummer of locatie. Geen analytics of trackers.',
  'privacy.notStored.address':
    'Je netwerkadres wordt alleen in het geheugen gebruikt, om het aanmaken van accounts en mislukte pogingen te beperken (hooguit een uur lang). De eigen logs van Sprinter bevatten nooit adressen, gebruikersnamen of reizen. De proxy die voor de server staat: {proxyLogs}.',
  'privacy.notStored.location':
    '‘Gebruik mijn locatie’ zoekt het dichtstbijzijnde station op je telefoon: je locatie gaat nooit naar de server en wordt nooit bewaard.',
  'privacy.notStored.phone':
    'Op deze telefoon bewaart Sprinter je laatste zoekresultaat en de stations van je laatste zoekopdrachten, zodat ze een herstart overleven; als je uitlogt, worden ze verwijderd. Ook bewaart Sprinter de taal die je koos en of je de installatietip hebt gesloten.',

  'privacy.howLong.title': 'Hoe lang',
  'privacy.howLong.account':
    'Je account en alles hierboven: tot je het verwijdert, een beheerder het verwijdert, of het niet is gebruikt gedurende {inactive}.',
  'privacy.howLong.session':
    'Een sessie loopt af {idle} na het laatste gebruik, en uiterlijk {max} nadat hij begon.',
  'privacy.howLong.audit': 'Auditregels over je account: {audit}.',
  'privacy.howLong.backups':
    'Verwijderde gegevens gaan meteen uit de database; back-ups van de server bewaren ze tot die back-ups worden verwijderd: {backups}.',

  'privacy.admin.title': 'Wat een beheerder kan',
  'privacy.admin.text':
    'Een beheerder van deze server ziet alleen accountgegevens (gebruikersnaam, wanneer het account is aangemaakt en voor het laatst gebruikt, en hoeveel uitkomsten, toegangssleutels en sessies het heeft), nooit je reizen of uitkomsten. Een beheerder kan een account uitschakelen of verwijderen, en kan voor elk account een herstellink maken: wie die link opent, kan een toegangssleutel aan het account toevoegen en erop inloggen. Elk gebruik van een herstellink, en elke actie van een beheerder op je account, staat onder "Recente beveiligingsgebeurtenissen" in je scherm Account.',

  'privacy.choice.title': 'Jouw gegevens, jouw keuze',
  'privacy.choice.text':
    'In het scherm Account kun je alles downloaden wat de server over je bewaart (exporteren) en je account met al zijn gegevens in één keer verwijderen. Je profielen pas je zelf aan en uitkomsten verwijder je zelf. Je kunt ook een klacht indienen bij de Autoriteit Persoonsgegevens.',

  'privacy.safety.title': 'Veiligheid',
  'privacy.safety.text':
    'Rennen tussen perrons doe je op eigen risico. Let op andere mensen, trappen en de perronrand, en houd nooit een deur tegen die dichtgaat. De gokken, kansen en looptijden van Sprinter zijn schattingen van Sprinter zelf, geen informatie van NS, en geen vervoerder staat garant voor deze verbindingen.',
} as const satisfies Translation<typeof en>;
