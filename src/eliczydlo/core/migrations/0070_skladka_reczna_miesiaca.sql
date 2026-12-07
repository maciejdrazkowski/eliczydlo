-- Kwota składek społecznych z działalności za JEDEN miesiąc, wpisana przez
-- właściciela ręcznie. Dotyczy wyłącznie pierwszego niepełnego miesiąca
-- (okres zaczyna się w trakcie miesiąca, art. 18 ust. 9 u.s.u.s.), za który
-- program odmawia wyliczenia. Kwota to SUMA składek zapłaconych za ten
-- miesiąc (emerytalne + rentowe + chorobowe + wypadkowe), bez podziału na
-- składniki: wystarcza zaliczce PIT i karcie składki zdrowotnej, a DRA
-- wymaga podziału, więc DRA za ten miesiąc nie powstaje z tej kwoty.
--
-- Kwota idzie napisem dziesiętnym z dwoma miejscami po przecinku (konwencja
-- kwot programu: TEXT, nigdy REAL), tak jak `podstawa_deklarowana` (0056).
-- Jeden wpis na parę (osoba, miesiąc): poprawka nadpisuje kwotę, a poprzednia
-- trafia do dziennika zdarzeń.
--
-- CZEGO TU CELOWO NIE MA: sprawdzenia, czy miesiąc naprawdę jest odmawiany,
-- i dodatniości kwoty. To jest reguła warstwy usług
-- (`podatki.skladki_spoleczne.zapisz_skladke_reczna`), bo zależy od kartoteki
-- i od reguł, a nie od samej tabeli.

CREATE TABLE IF NOT EXISTS skladka_reczna_miesiaca (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    miesiac TEXT NOT NULL
        CHECK (miesiac GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),

    kwota TEXT NOT NULL
        CHECK (kwota GLOB '[0-9]*[0-9].[0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (ubezpieczony_id, miesiac)
);

CREATE TRIGGER IF NOT EXISTS trg_skladka_reczna_miesiaca_entity_id
AFTER INSERT ON skladka_reczna_miesiaca
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE skladka_reczna_miesiaca
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
