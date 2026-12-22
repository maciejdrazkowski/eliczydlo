-- Dane z art. 36 ust. 10 ustawy o systemie ubezpieczeń społecznych, które zgłoszenie ZUA i ZZA niesie, a kartoteka
-- dotąd nie miała. Blok IV (`t_DEOZ` w kedu_5_7.xsd): nazwisko rodowe (p2) i obywatelstwo (p3). Płeć (p4) program
-- czyta z PESEL-u, więc kolumny na nią nie ma. Wykonywany zawód (ZUA X.01, ZZA V.02) i kod oddziału NFZ (ZUA VII.02,
-- ZZA VI.02). Adresy: zameldowania (ZUA XI, ZZA VIII), zamieszkania (ZUA XII, ZZA IX) i do korespondencji
-- (ZUA XIII, ZZA X). Adres do korespondencji nie ma gminy, bo t_ADKB jej nie niesie.
--
-- Dla osób dodanych przed tą migracją wszystkie kolumny są puste. Puste pole zgłoszenia odmawia z nazwą pola,
-- nie wpisuje wartości zastępczej. Puste adresy zamieszkania i do korespondencji znaczą to samo co na formularzu:
-- adres jest taki jak zameldowania, więc bloku nie wypełnia się.
--
-- Kody są tylko sprawdzone co do formatu: kod zawodu 6 cyfr, kod oddziału NFZ 3 cyfry, kod pocztowy 5 cyfr.
ALTER TABLE ubezpieczony ADD COLUMN nazwisko_rodowe TEXT
    CHECK (nazwisko_rodowe IS NULL OR (trim(nazwisko_rodowe) <> '' AND length(nazwisko_rodowe) <= 31));

ALTER TABLE ubezpieczony ADD COLUMN obywatelstwo TEXT
    CHECK (obywatelstwo IS NULL OR (trim(obywatelstwo) <> '' AND length(obywatelstwo) <= 22));

ALTER TABLE ubezpieczony ADD COLUMN kod_zawodu TEXT
    CHECK (kod_zawodu IS NULL OR kod_zawodu GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]');

ALTER TABLE ubezpieczony ADD COLUMN kod_oddzialu_nfz TEXT
    CHECK (kod_oddzialu_nfz IS NULL OR kod_oddzialu_nfz GLOB '[0-9][0-9][0-9]');

ALTER TABLE ubezpieczony ADD COLUMN zameldowanie_kod TEXT
    CHECK (zameldowanie_kod IS NULL OR zameldowanie_kod GLOB '[0-9][0-9][0-9][0-9][0-9]');

ALTER TABLE ubezpieczony ADD COLUMN zameldowanie_miejscowosc TEXT
    CHECK (zameldowanie_miejscowosc IS NULL OR (trim(zameldowanie_miejscowosc) <> '' AND length(zameldowanie_miejscowosc) <= 26));

ALTER TABLE ubezpieczony ADD COLUMN zameldowanie_gmina TEXT
    CHECK (zameldowanie_gmina IS NULL OR (trim(zameldowanie_gmina) <> '' AND length(zameldowanie_gmina) <= 26));

ALTER TABLE ubezpieczony ADD COLUMN zameldowanie_ulica TEXT
    CHECK (zameldowanie_ulica IS NULL OR (trim(zameldowanie_ulica) <> '' AND length(zameldowanie_ulica) <= 30));

ALTER TABLE ubezpieczony ADD COLUMN zameldowanie_dom TEXT
    CHECK (zameldowanie_dom IS NULL OR (trim(zameldowanie_dom) <> '' AND length(zameldowanie_dom) <= 7));

ALTER TABLE ubezpieczony ADD COLUMN zameldowanie_lokal TEXT
    CHECK (zameldowanie_lokal IS NULL OR (trim(zameldowanie_lokal) <> '' AND length(zameldowanie_lokal) <= 7));

ALTER TABLE ubezpieczony ADD COLUMN zameldowanie_telefon TEXT
    CHECK (zameldowanie_telefon IS NULL OR (trim(zameldowanie_telefon) <> '' AND length(zameldowanie_telefon) <= 12));

ALTER TABLE ubezpieczony ADD COLUMN zamieszkanie_kod TEXT
    CHECK (zamieszkanie_kod IS NULL OR zamieszkanie_kod GLOB '[0-9][0-9][0-9][0-9][0-9]');

ALTER TABLE ubezpieczony ADD COLUMN zamieszkanie_miejscowosc TEXT
    CHECK (zamieszkanie_miejscowosc IS NULL OR (trim(zamieszkanie_miejscowosc) <> '' AND length(zamieszkanie_miejscowosc) <= 26));

ALTER TABLE ubezpieczony ADD COLUMN zamieszkanie_gmina TEXT
    CHECK (zamieszkanie_gmina IS NULL OR (trim(zamieszkanie_gmina) <> '' AND length(zamieszkanie_gmina) <= 26));

ALTER TABLE ubezpieczony ADD COLUMN zamieszkanie_ulica TEXT
    CHECK (zamieszkanie_ulica IS NULL OR (trim(zamieszkanie_ulica) <> '' AND length(zamieszkanie_ulica) <= 30));

ALTER TABLE ubezpieczony ADD COLUMN zamieszkanie_dom TEXT
    CHECK (zamieszkanie_dom IS NULL OR (trim(zamieszkanie_dom) <> '' AND length(zamieszkanie_dom) <= 7));

ALTER TABLE ubezpieczony ADD COLUMN zamieszkanie_lokal TEXT
    CHECK (zamieszkanie_lokal IS NULL OR (trim(zamieszkanie_lokal) <> '' AND length(zamieszkanie_lokal) <= 7));

ALTER TABLE ubezpieczony ADD COLUMN zamieszkanie_telefon TEXT
    CHECK (zamieszkanie_telefon IS NULL OR (trim(zamieszkanie_telefon) <> '' AND length(zamieszkanie_telefon) <= 12));

ALTER TABLE ubezpieczony ADD COLUMN korespondencja_kod TEXT
    CHECK (korespondencja_kod IS NULL OR korespondencja_kod GLOB '[0-9][0-9][0-9][0-9][0-9]');

ALTER TABLE ubezpieczony ADD COLUMN korespondencja_miejscowosc TEXT
    CHECK (korespondencja_miejscowosc IS NULL OR (trim(korespondencja_miejscowosc) <> '' AND length(korespondencja_miejscowosc) <= 26));

ALTER TABLE ubezpieczony ADD COLUMN korespondencja_ulica TEXT
    CHECK (korespondencja_ulica IS NULL OR (trim(korespondencja_ulica) <> '' AND length(korespondencja_ulica) <= 30));

ALTER TABLE ubezpieczony ADD COLUMN korespondencja_dom TEXT
    CHECK (korespondencja_dom IS NULL OR (trim(korespondencja_dom) <> '' AND length(korespondencja_dom) <= 7));

ALTER TABLE ubezpieczony ADD COLUMN korespondencja_lokal TEXT
    CHECK (korespondencja_lokal IS NULL OR (trim(korespondencja_lokal) <> '' AND length(korespondencja_lokal) <= 7));

ALTER TABLE ubezpieczony ADD COLUMN korespondencja_telefon TEXT
    CHECK (korespondencja_telefon IS NULL OR (trim(korespondencja_telefon) <> '' AND length(korespondencja_telefon) <= 12));
