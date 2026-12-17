-- Migracja 0238: faktury VAT RR (art. 116 ustawy o VAT) i rolnicy ryczałtowi, od których je nabywamy.
--
-- Faktura VAT RR dokumentuje nabycie produktów rolnych od rolnika ryczałtowego i nie jest fakturą
-- ustrukturyzowaną, dopóki rolnik nie wskaże nabywcy w KSeF (art. 116 ust. 3b–3c, 3i). Program
-- wystawia ją poza KSeF, więc rolnik z `wskazany_w_ksef = 1` ma odmowę przy wystawieniu.
--
-- Faktura RR trafia do `faktura_zakupu` dopiero przy zapłacie: wtedy wiadomo, czy zwrot podatku
-- zwiększa podatek naliczony (art. 116 ust. 6), a KPiR i rejestr zakupu dostają jeden wpis.
-- Dopóki faktury nie ma zapłaty, `faktura_zakupu_id` jest pusty i ogólne księgowanie jej nie widzi.

CREATE TABLE IF NOT EXISTS rolnik_ryczaltowy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL CHECK (length(trim(nazwa)) > 0),
    adres TEXT NOT NULL CHECK (length(trim(adres)) > 0),
    pesel TEXT CHECK (pesel IS NULL OR (length(pesel) = 11 AND pesel NOT GLOB '*[^0-9]*')),
    nip TEXT CHECK (nip IS NULL OR (length(nip) = 10 AND nip NOT GLOB '*[^0-9]*')),
    -- Numer NRB bez spacji. Zapłata na ten rachunek jest warunkiem zwrotu z art. 116 ust. 6 pkt 2.
    rachunek TEXT CHECK (rachunek IS NULL OR (length(rachunek) = 26 AND rachunek NOT GLOB '*[^0-9]*')),
    -- Oświadczenie rolnika z art. 116 ust. 3–4 (zwolnienie z art. 43 ust. 1 pkt 3), data jego złożenia.
    data_oswiadczenia TEXT NOT NULL CHECK (length(data_oswiadczenia) = 10),
    wskazany_w_ksef INTEGER NOT NULL CHECK (wskazany_w_ksef IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    -- Art. 116 ust. 2 pkt 2: numer identyfikacji podatkowej albo PESEL dostawcy.
    CHECK (pesel IS NOT NULL OR nip IS NOT NULL)
);

CREATE TRIGGER IF NOT EXISTS trg_rolnik_ryczaltowy_entity_id
AFTER INSERT ON rolnik_ryczaltowy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rolnik_ryczaltowy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS faktura_rr (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rolnik_id INTEGER NOT NULL REFERENCES rolnik_ryczaltowy (id),
    rok INTEGER NOT NULL,
    numer_kolejny INTEGER NOT NULL CHECK (numer_kolejny > 0),
    numer TEXT NOT NULL UNIQUE,                   -- 'RR/RRRR/NNNN': osobna seria, nie numeracja faktur sprzedaży
    data_nabycia TEXT NOT NULL CHECK (length(data_nabycia) = 10),
    data_wystawienia TEXT NOT NULL CHECK (length(data_wystawienia) = 10),
    -- Art. 116 ust. 6 pkt 1: nabycie związane z dostawą opodatkowaną. Wybór człowieka przy wystawieniu.
    zwiazane_z_dostawa INTEGER NOT NULL CHECK (zwiazane_z_dostawa IN (0, 1)),
    produkt TEXT NOT NULL CHECK (length(trim(produkt)) > 0),
    jednostka TEXT NOT NULL CHECK (length(trim(jednostka)) > 0),
    ilosc TEXT NOT NULL,                          -- Decimal jako TEXT, dodatni
    cena_jednostkowa TEXT NOT NULL,               -- bez kwoty zwrotu, Decimal jako TEXT
    wartosc_netto TEXT NOT NULL,                  -- art. 116 ust. 2 pkt 8, bez zwrotu
    stawka_zwrotu TEXT NOT NULL,                  -- ułamek z rejestru reguł, np. '0.07'
    kwota_zwrotu TEXT NOT NULL,                   -- art. 116 ust. 2 pkt 10
    wartosc_brutto TEXT NOT NULL,                 -- art. 116 ust. 2 pkt 11: netto + zwrot
    -- Wypełniane przy zapłacie: wtedy powstaje wiersz `faktura_zakupu` i wpisy KPiR i rejestru.
    faktura_zakupu_id INTEGER UNIQUE REFERENCES faktura_zakupu (id),
    data_zaplaty TEXT CHECK (data_zaplaty IS NULL OR length(data_zaplaty) = 10),
    forma_zaplaty TEXT CHECK (forma_zaplaty IS NULL OR forma_zaplaty IN ('przelew', 'gotowka')),
    rachunek_zaplaty TEXT CHECK (rachunek_zaplaty IS NULL OR (length(rachunek_zaplaty) = 26 AND rachunek_zaplaty NOT GLOB '*[^0-9]*')),
    -- Decyzja o zwrocie z art. 116 ust. 6 i przepis, na którym się opiera (ślad dla listy i wydruku).
    ma_prawo_odliczenia INTEGER CHECK (ma_prawo_odliczenia IS NULL OR ma_prawo_odliczenia IN (0, 1)),
    powod_odliczenia TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rok, numer_kolejny),
    CHECK ((data_zaplaty IS NULL) = (forma_zaplaty IS NULL)),
    CHECK ((data_zaplaty IS NULL) = (faktura_zakupu_id IS NULL)),
    CHECK ((data_zaplaty IS NULL) = (ma_prawo_odliczenia IS NULL)),
    CHECK (forma_zaplaty IS NULL OR forma_zaplaty = 'przelew' OR rachunek_zaplaty IS NULL)
);

CREATE INDEX IF NOT EXISTS idx_faktura_rr_rolnik ON faktura_rr (rolnik_id);

CREATE TRIGGER IF NOT EXISTS trg_faktura_rr_entity_id
AFTER INSERT ON faktura_rr
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_rr
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
