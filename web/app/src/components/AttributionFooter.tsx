/** Data attribution (licences: CC0, CC BY 4.0, ODbL). No NS logo, by NS's rules. */
export function AttributionFooter() {
  return (
    <footer className="attribution">
      <p>
        Timetables: GTFS-NL by OVapi from NDOV Loket data (CC0). Delay history:{' '}
        <a href="https://www.rijdendetreinen.nl/en/open-data" rel="noopener noreferrer">
          Rijden de Treinen
        </a>{' '}
        (CC BY 4.0). Station maps: ©{' '}
        <a href="https://www.openstreetmap.org/copyright" rel="noopener noreferrer">
          OpenStreetMap contributors
        </a>{' '}
        (ODbL).
      </p>
      <p>Sprinter&apos;s transfer estimates are its own, not NS information.</p>
    </footer>
  );
}
