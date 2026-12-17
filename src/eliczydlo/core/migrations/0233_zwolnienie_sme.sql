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

-- Kurs euro NBP, którym program przelicza faktury w złotych na euro przy limicie obrotu UE.
-- `dzien` to dzień ogłoszenia kursu, czyli ostatni dzień roboczy przed dniem sprzedaży
-- (art. 31a ust. 1 ustawy o VAT). Kurs wpisuje człowiek z tabeli NBP, z jej numerem jako dowodem.
CREATE TABLE IF NOT EXISTS kurs_euro_sme (
    dzien TEXT PRIMARY KEY CHECK (date(dzien) IS dzien),
    kurs TEXT NOT NULL CHECK (kurs GLOB '[0-9]*' AND CAST(kurs AS REAL) > 0),
    tabela TEXT NOT NULL CHECK (trim(tabela) <> ''),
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
