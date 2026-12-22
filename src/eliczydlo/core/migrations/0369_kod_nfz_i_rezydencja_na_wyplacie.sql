-- Kod oddziału NFZ to jeden z szesnastu kodów wojewódzkich: 01R (dolnośląski) do 16R (zachodniopomorski),
-- czyli dwie cyfry i litera R. Poprzednia kolumna przyjmowała tylko trzy cyfry, więc żaden prawdziwy kod
-- się w niej nie mieścił. Ta sama długość (3 znaki) mieści się w `t_KodNFZ_3` schematu ZUS (kedu_5_7).
--
-- SQLite nie zmienia CHECK kolumny, więc kolumna powstaje od nowa. Stare wartości trzycyfrowe nie są kodami
-- żadnego oddziału i się ich nie przenosi: kolumna zaczyna pusta, a człowiek wpisuje kod z listy
-- (`place osoba dane`). Zgłoszenie bez kodu odmawia z nazwą pola, zanim powstanie plik.
ALTER TABLE ubezpieczony ADD COLUMN kod_oddzialu_nfz_v2 TEXT
    CHECK (kod_oddzialu_nfz_v2 IS NULL OR kod_oddzialu_nfz_v2 IN (
        '01R', '02R', '03R', '04R', '05R', '06R', '07R', '08R',
        '09R', '10R', '11R', '12R', '13R', '14R', '15R', '16R'
    ));

ALTER TABLE ubezpieczony DROP COLUMN kod_oddzialu_nfz;

ALTER TABLE ubezpieczony RENAME COLUMN kod_oddzialu_nfz_v2 TO kod_oddzialu_nfz;

-- Rezydencja odbiorcy na dzień wypłaty. Dywidenda i odsetki czytały kraj z dzisiejszej kartoteki, więc zmiana
-- kraju po wypłacie przenosiła ją do innej deklaracji (IFT za rok wypłaty tracił wiersz albo dostawał cudzy).
-- Wiersz wypłaty niesie teraz swoją rezydencję i czyta ją zestawienie. NULL w `rezydencja_kraj` znaczy wypłatę
-- zapisaną bez rezydencji: zestawienie o nią pyta, a wpisanie rezydencji ją uzupełnia.
ALTER TABLE dywidenda ADD COLUMN rezydencja_osoba TEXT
    CHECK (rezydencja_osoba IS NULL OR rezydencja_osoba IN ('fizyczna', 'prawna'));
ALTER TABLE dywidenda ADD COLUMN rezydencja_kraj TEXT
    CHECK (rezydencja_kraj IS NULL OR (length(rezydencja_kraj) = 2 AND rezydencja_kraj GLOB '[A-Z][A-Z]'));
ALTER TABLE dywidenda ADD COLUMN rezydencja_cert_data TEXT
    CHECK (rezydencja_cert_data IS NULL OR rezydencja_cert_data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');
ALTER TABLE dywidenda ADD COLUMN rezydencja_cert_wazny_do TEXT
    CHECK (rezydencja_cert_wazny_do IS NULL OR rezydencja_cert_wazny_do GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');

ALTER TABLE odsetki_wspolnika ADD COLUMN rezydencja_osoba TEXT
    CHECK (rezydencja_osoba IS NULL OR rezydencja_osoba IN ('fizyczna', 'prawna'));
ALTER TABLE odsetki_wspolnika ADD COLUMN rezydencja_kraj TEXT
    CHECK (rezydencja_kraj IS NULL OR (length(rezydencja_kraj) = 2 AND rezydencja_kraj GLOB '[A-Z][A-Z]'));
ALTER TABLE odsetki_wspolnika ADD COLUMN rezydencja_cert_data TEXT
    CHECK (rezydencja_cert_data IS NULL OR rezydencja_cert_data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');
ALTER TABLE odsetki_wspolnika ADD COLUMN rezydencja_cert_wazny_do TEXT
    CHECK (rezydencja_cert_wazny_do IS NULL OR rezydencja_cert_wazny_do GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');

-- Wypłaty sprzed tej migracji dostają rezydencję z kartoteki w dniu migracji: to ta, której program używał dotąd.
-- Jeśli kraj zmieniono przed tą migracją, baza tego nie pokazuje: ten przypadek sprawdza się ręcznie.
UPDATE dywidenda SET
    rezydencja_osoba = (SELECT r.osoba FROM rezydencja_odbiorcy r WHERE r.odbiorca = dywidenda.wspolnik),
    rezydencja_kraj = (SELECT r.kraj FROM rezydencja_odbiorcy r WHERE r.odbiorca = dywidenda.wspolnik),
    rezydencja_cert_data = (SELECT r.cert_data FROM rezydencja_odbiorcy r WHERE r.odbiorca = dywidenda.wspolnik),
    rezydencja_cert_wazny_do = (SELECT r.cert_wazny_do FROM rezydencja_odbiorcy r WHERE r.odbiorca = dywidenda.wspolnik)
WHERE wspolnik IN (SELECT odbiorca FROM rezydencja_odbiorcy);

UPDATE odsetki_wspolnika SET
    rezydencja_osoba = (SELECT r.osoba FROM rezydencja_odbiorcy r WHERE r.odbiorca = odsetki_wspolnika.wspolnik),
    rezydencja_kraj = (SELECT r.kraj FROM rezydencja_odbiorcy r WHERE r.odbiorca = odsetki_wspolnika.wspolnik),
    rezydencja_cert_data = (SELECT r.cert_data FROM rezydencja_odbiorcy r WHERE r.odbiorca = odsetki_wspolnika.wspolnik),
    rezydencja_cert_wazny_do = (SELECT r.cert_wazny_do FROM rezydencja_odbiorcy r WHERE r.odbiorca = odsetki_wspolnika.wspolnik)
WHERE wspolnik IN (SELECT odbiorca FROM rezydencja_odbiorcy);
