-- Rezydencja podatkowa odbiorcy wypłat spółki: wspólnika (dywidenda, zaliczka, odsetki od pożyczki)
-- albo kontrahenta. Klucz to nazwa tak, jak zapisana jest w `dywidenda.wspolnik` i
-- `odsetki_wspolnika.wspolnik`. Odbiorca bez wiersza nie ma rezydencji i nie jest zgadywany:
-- wypłata zapisuje się normalnie i trafia do skrzynki jako pytanie.
--
-- `ubezpieczony_id` wiąże wiersz z osobą z kartoteki płacowej, której wypłaty idą z umowy
-- zlecenia albo dzieła. Nazwa nie wystarcza: dwie osoby mogą mieć to samo imię i nazwisko.
-- Jedna osoba ma co najwyżej jeden wiersz (indeks unikalny niżej). Osoba z kartoteki to osoba
-- fizyczna, więc przy innej osobie CHECK odmawia.
--
-- `osoba` rozstrzyga formularz przy nierezydencie: fizyczna to IFT-1R (art. 42 ust. 2 pkt 2 PIT),
-- prawna to IFT-2R (CIT). `kraj` to kod ISO 3166-1 alfa-2 wpisany przez człowieka, bez wartości
-- domyślnej. Certyfikat rezydencji to data wystawienia i ważność do; dotyczy tylko kraju innego
-- niż Polska, bo rezydent Polski go nie przedstawia.
CREATE TABLE IF NOT EXISTS rezydencja_odbiorcy (
    odbiorca TEXT PRIMARY KEY
        CHECK (length(trim(odbiorca)) > 0 AND odbiorca = trim(odbiorca)),
    osoba TEXT NOT NULL CHECK (osoba IN ('fizyczna', 'prawna')),
    kraj TEXT NOT NULL CHECK (length(kraj) = 2 AND kraj GLOB '[A-Z][A-Z]'),
    cert_data TEXT
        CHECK (cert_data IS NULL OR cert_data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
        CHECK (cert_data IS NULL OR date(cert_data) IS cert_data),
    cert_wazny_do TEXT
        CHECK (cert_wazny_do IS NULL OR cert_wazny_do GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
        CHECK (cert_wazny_do IS NULL OR date(cert_wazny_do) IS cert_wazny_do),
    ubezpieczony_id INTEGER REFERENCES ubezpieczony (id),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    -- Certyfikat występuje razem albo wcale, nie wcześniej niż wystawiony.
    CHECK ((cert_data IS NULL) = (cert_wazny_do IS NULL)),
    CHECK (cert_data IS NULL OR cert_wazny_do >= cert_data),
    CHECK (kraj <> 'PL' OR cert_data IS NULL),
    CHECK (ubezpieczony_id IS NULL OR osoba = 'fizyczna')
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_rezydencja_odbiorcy_ubezpieczony
    ON rezydencja_odbiorcy (ubezpieczony_id) WHERE ubezpieczony_id IS NOT NULL;

CREATE TRIGGER IF NOT EXISTS trg_rezydencja_odbiorcy_entity_id
AFTER INSERT ON rezydencja_odbiorcy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rezydencja_odbiorcy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Podstawa zaliczki pozycji listy płac: 'rezydent' (skala jak dla rezydenta) albo 'ryczalt_20' (zlecenie
-- i dzieło nierezydenta, art. 29 ust. 1 pkt 1 PIT). Zapisuje ją pozycja w chwili policzenia, a zatwierdzenie
-- odmawia, gdy bieżąca rezydencja osoby daje inną podstawę. Pozycje zapisane przed tą migracją dostają
-- 'rezydent', bo program liczył wtedy każdą zaliczkę jak dla rezydenta; bez tego wypadłyby z PIT-4R, PIT-11
-- i PIT-8AR.
ALTER TABLE pozycja_listy_plac ADD COLUMN podstawa_zaliczki TEXT
    CHECK (podstawa_zaliczki IS NULL OR podstawa_zaliczki IN ('rezydent', 'ryczalt_20'));

UPDATE pozycja_listy_plac SET podstawa_zaliczki = 'rezydent';
