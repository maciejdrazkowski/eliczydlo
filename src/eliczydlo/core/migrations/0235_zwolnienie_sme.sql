-- Zwolnienie w innym państwie UE (procedura SME, art. 113b ustawy o VAT).
--
-- Jeden wiersz na podmiot (`id = 1`, jak `podmiot`): numer identyfikacyjny EX nadany przez
-- naczelnika urzędu skarbowego (art. 113b ust. 4 pkt 1) i państwa, w których podatnik z niego
-- korzysta. `od` to dzień, od którego numer obowiązuje. Numer nie zależy od okresu profilu
-- podatkowego, więc nie trafia do `profil_podatkowy` ani `profil_vat_spolki` (oba mają okna).
CREATE TABLE IF NOT EXISTS zwolnienie_sme (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    numer_ex TEXT NOT NULL CHECK (numer_ex GLOB 'PL[A-Z0-9]*EX' AND length(numer_ex) BETWEEN 4 AND 24),
    -- Kody ISO państw członkowskich rozdzielone przecinkami, bez PL, posortowane.
    panstwa TEXT NOT NULL CHECK (trim(panstwa) <> ''),
    od TEXT NOT NULL CHECK (date(od) IS od),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_zwolnienie_sme_entity_id
AFTER INSERT ON zwolnienie_sme
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zwolnienie_sme
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Kurs euro EBC do limitu obrotu UE (art. 113a ust. 8 w zw. z art. 113b ust. 21 ustawy o VAT): jeden
-- na rok, z pierwszego dnia roku albo z dnia, w którym EBC go opublikował, gdy pierwszego nie było.
-- Kurs z dnia faktury tu nie wchodzi: przepis nie każe przeliczać według niego. Program nie ma
-- źródła EBC, więc kurs wpisuje człowiek, z opisem źródła w `zrodlo` i dniem kursu w `dzien_kursu`.
CREATE TABLE IF NOT EXISTS kurs_euro_sme (
    rok INTEGER PRIMARY KEY CHECK (rok BETWEEN 2000 AND 2999),
    kurs TEXT NOT NULL CHECK (kurs GLOB '[0-9]*' AND CAST(kurs AS REAL) > 0),
    dzien_kursu TEXT NOT NULL CHECK (date(dzien_kursu) IS dzien_kursu),
    zrodlo TEXT NOT NULL CHECK (trim(zrodlo) <> ''),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_kurs_euro_sme_entity_id
AFTER INSERT ON kurs_euro_sme
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE kurs_euro_sme
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
