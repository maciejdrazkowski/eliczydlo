-- Migracja 0302 (gałąź flota-W02).
--
-- 1. Punkt zwolnienia 152–154 zapisany na pozycji listy w chwili liczenia. PIT-11 i zestawienia czytają go z pozycji,
--    a nie z bieżącej karty zwolnienia, więc zmiana albo skasowanie zwolnienia nie przepisuje wykazanych punktów.
--    Pozycje sprzed tej migracji dostają punkt z karty zwolnienia, jaki był wtedy w bazie (jedyne, co program zna).
--    Pozycje bez zwolnienia 152–154 zostają NULL.
-- 2. Status osoby (prawo do emerytury lub renty, stopień niepełnosprawności) z datą od. Kod tytułu w DRA, RCA i ZUA
--    bierze status na miesiąc, którego dotyczy pozycja. Wpisy sprzed tej migracji dostają datę od 0001-01-01,
--    czyli obowiązują od zawsze, jak wcześniej.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN rodzaj_152_154 TEXT
    CHECK (rodzaj_152_154 IN ('powrot_152', 'rodzina_153', 'emeryt_154'));

UPDATE pozycja_listy_plac
   SET rodzaj_152_154 = (
       SELECT z.rodzaj FROM umowa_zwolnienie_art21 AS z
        WHERE z.umowa_placowa_id = pozycja_listy_plac.umowa_placowa_id
   )
 WHERE CAST(zwolniony_152_154 AS REAL) > 0;

CREATE TABLE IF NOT EXISTS ubezpieczony_status_historia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),
    od_dnia TEXT NOT NULL CHECK (date(od_dnia) IS od_dnia),
    prawo_emerytury_renty TEXT NOT NULL CHECK (prawo_emerytury_renty IN ('0', '1', '2')),
    stopien_niepelnosprawnosci TEXT NOT NULL CHECK (stopien_niepelnosprawnosci IN ('0', '1', '2', '3', '4')),
    UNIQUE (ubezpieczony_id, od_dnia)
);

INSERT INTO ubezpieczony_status_historia (ubezpieczony_id, od_dnia, prawo_emerytury_renty, stopien_niepelnosprawnosci)
SELECT id, '0001-01-01', prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony;

-- Nowa osoba dostaje wpis startowy z tymi samymi polami co karta, obowiązujący od zawsze.
CREATE TRIGGER IF NOT EXISTS trg_ubezpieczony_status_poczatkowy AFTER INSERT ON ubezpieczony
BEGIN
    INSERT INTO ubezpieczony_status_historia (ubezpieczony_id, od_dnia, prawo_emerytury_renty, stopien_niepelnosprawnosci)
    VALUES (NEW.id, '0001-01-01', NEW.prawo_emerytury_renty, NEW.stopien_niepelnosprawnosci);
END;

COMMIT;
