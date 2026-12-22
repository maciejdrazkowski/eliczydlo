-- Rachunek VAT (art. 108b, 108d ustawy o VAT).
--
-- `wniosek_rachunek_vat`: wniosek o zgodę na przekazanie środków z rachunku VAT na rachunek
-- rozliczeniowy (art. 108b ust. 1). Naczelnik wydaje postanowienie w terminie 60 dni od otrzymania
-- wniosku (ust. 3); termin liczy program, a wynik i datę postanowienia wpisuje człowiek z dokumentu.
-- Brak postanowienia to para NULL-NULL: wniosek otwarty, skrzynka pilnuje terminu.
--
-- `obnizenie_zobowiazania_vat`: zapłata podatku z rachunku VAT przed terminem (art. 108d ust. 1).
-- Jeden wpis na okres rozliczeniowy: S = Z x r x n / 360 liczy program, a stopa r jest wpisana przez
-- człowieka ze źródłem, bo program nie ma aktualnej stopy referencyjnej NBP w rejestrze.

CREATE TABLE IF NOT EXISTS wniosek_rachunek_vat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rachunek_vat TEXT NOT NULL CHECK (length(trim(rachunek_vat)) > 0),
    -- Rachunek, na który mają wrócić środki (rachunek bankowy albo w SKOK), jak we wniosku.
    rachunek_docelowy TEXT NOT NULL CHECK (length(trim(rachunek_docelowy)) > 0),
    -- Wysokość środków, jaką podatnik wnosi do przekazania (art. 108b ust. 2), w złotych.
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    data_zlozenia TEXT NOT NULL CHECK (length(data_zlozenia) = 10),
    -- Postanowienie: `zgoda` (postanowienie z wysokością środków, ust. 3) albo `odmowa` (decyzja, ust. 5).
    data_postanowienia TEXT CHECK (data_postanowienia IS NULL OR length(data_postanowienia) = 10),
    wynik TEXT CHECK (wynik IS NULL OR wynik IN ('zgoda', 'odmowa')),
    -- Wysokość środków z postanowienia; przy odmowie pusta.
    kwota_przekazana TEXT,
    uwagi TEXT,
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((data_postanowienia IS NULL) = (wynik IS NULL)),
    CHECK (wynik = 'zgoda' OR kwota_przekazana IS NULL)
);

CREATE TRIGGER IF NOT EXISTS trg_wniosek_rachunek_vat_entity_id
AFTER INSERT ON wniosek_rachunek_vat
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wniosek_rachunek_vat
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS obnizenie_zobowiazania_vat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Okres rozliczeniowy 'RRRR-MM', jak w rejestrze VAT; wpis dotyczy jednej deklaracji.
    okres TEXT NOT NULL UNIQUE CHECK (length(okres) = 7),
    -- Z: zobowiązanie z deklaracji przed obniżeniem, w złotych (wpisane przez człowieka).
    zobowiazanie TEXT NOT NULL CHECK (length(zobowiazanie) > 0),
    data_zaplaty TEXT NOT NULL CHECK (length(data_zaplaty) = 10),
    -- Termin zapłaty podatku; n liczy się do tego dnia włącznie (art. 108d ust. 1).
    termin TEXT NOT NULL CHECK (length(termin) = 10),
    -- n: dni od dnia obciążenia rachunku z wyłączeniem tego dnia, do terminu włącznie.
    dni INTEGER NOT NULL CHECK (dni > 0),
    -- r w procentach, jak w komunikacie NBP (np. '5,75').
    stopa_procent TEXT NOT NULL CHECK (length(stopa_procent) > 0),
    -- Skąd wzięto stopę r. Bez źródła wpis nie zostaje zapisany.
    zrodlo_stopy TEXT NOT NULL CHECK (length(trim(zrodlo_stopy)) > 0),
    -- S: kwota obniżenia, w pełnych złotych (art. 108d ust. 2 i art. 63 § 1 OP).
    obnizenie TEXT NOT NULL CHECK (length(obnizenie) > 0),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_obnizenie_zobowiazania_vat_entity_id
AFTER INSERT ON obnizenie_zobowiazania_vat
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE obnizenie_zobowiazania_vat
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
