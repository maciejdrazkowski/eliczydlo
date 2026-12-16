-- Korekty odliczenia VAT dla środków trwałych i pojazdów (art. 86a i art. 91 ust. 7a
-- ustawy o VAT). Obie tabele są wejściem człowieka, nie wynikiem liczenia: program nie wie,
-- czy pojazd jest używany wyłącznie do działalności, ani kiedy zmieniono przeznaczenie.

-- Pojazd wpisany przy zakupie: udział odliczenia (art. 86a ust. 1 albo 3) i dane, z których
-- wynika prawo do pełnego odliczenia (przewóz 10 osób, ewidencja przebiegu). Udział 1
-- wymaga jednej z tych podstaw; sprawdza to usługa, nie schemat.
CREATE TABLE IF NOT EXISTS rejestr_vat_pojazd (
    faktura_zakupu_id INTEGER PRIMARY KEY REFERENCES faktura_zakupu (id),
    przewoz_10_osob INTEGER NOT NULL CHECK (przewoz_10_osob IN (0, 1)),
    ewidencja_przebiegu INTEGER NOT NULL CHECK (ewidencja_przebiegu IN (0, 1)),
    -- Decimal: 0.5 (połowa VAT) albo 1 (pełne odliczenie).
    udzial TEXT NOT NULL CHECK (udzial IN ('0.5', '1')),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_pojazd_entity_id
AFTER INSERT ON rejestr_vat_pojazd
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_pojazd
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Zmiana prawa do odliczenia środka trwałego (art. 91 ust. 7a): od `data_zmiany` odliczenie
-- jest takie, jak w tym wierszu. Korekta to różnica względem poprzedniego stanu (zakupu
-- albo wcześniejszej zmiany), rozłożona na pięć lat w rejestrze JPK.
CREATE TABLE IF NOT EXISTS rejestr_vat_zmiana_przeznaczenia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
    data_zmiany TEXT NOT NULL CHECK (date(data_zmiany) IS data_zmiany),
    prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    proporcja_odliczenia TEXT CHECK (proporcja_odliczenia IS NULL OR prawo_do_odliczenia = 'czesciowe'),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_rejestr_vat_zmiana_przeznaczenia_faktura
    ON rejestr_vat_zmiana_przeznaczenia (faktura_zakupu_id, data_zmiany);

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_zmiana_przeznaczenia_entity_id
AFTER INSERT ON rejestr_vat_zmiana_przeznaczenia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_zmiana_przeznaczenia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
