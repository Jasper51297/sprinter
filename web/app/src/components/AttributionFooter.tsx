/** Data attribution (licences: CC0, CC BY 4.0, ODbL). No NS logo, by NS's rules. */
import { t } from '../i18n/index.ts';
import { Trans } from '../i18n/react.tsx';

// i18n-ignore: the name of the data source, the same in every language
const RIJDEN_DE_TREINEN = 'Rijden de Treinen';

export function AttributionFooter() {
  return (
    <footer className="attribution">
      <p>
        <Trans
          k="footer.data"
          params={{
            rdt: (
              <a href="https://www.rijdendetreinen.nl/en/open-data" rel="noopener noreferrer">
                {RIJDEN_DE_TREINEN}
              </a>
            ),
            osm: (
              <a href="https://www.openstreetmap.org/copyright" rel="noopener noreferrer">
                {t('footer.osm')}
              </a>
            ),
          }}
        />
      </p>
      <p>{t('footer.estimates')}</p>
    </footer>
  );
}
