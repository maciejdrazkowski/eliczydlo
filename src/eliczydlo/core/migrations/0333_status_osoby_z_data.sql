-- Status osoby (prawo do emerytury lub renty, stopień niepełnosprawności) z miesiącem obowiązywania.
-- Kod tytułu w DRA, RCA, ZUA i ZWUA bierze status obowiązujący w miesiącu dokumentu, więc status nie może
-- być jedną wartością na karcie osoby: korekta za miesiąc sprzed emerytury nie może dostać kodu z emeryturą.
CREATE TABLE status_osoby (
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),
    obowiazuje_od TEXT NOT NULL CHECK (obowiazuje_od GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    prawo_emerytury_renty TEXT NOT NULL CHECK (prawo_emerytury_renty IN ('0', '1', '2')),
    stopien_niepelnosprawnosci TEXT NOT NULL CHECK (stopien_niepelnosprawnosci IN ('0', '1', '2', '3', '4')),
    PRIMARY KEY (ubezpieczony_id, obowiazuje_od)
);

-- Stan zapisany przed tą migracją nie miał daty: obowiązuje od początku, czyli od 1900-01.
INSERT INTO status_osoby (ubezpieczony_id, obowiazuje_od, prawo_emerytury_renty, stopien_niepelnosprawnosci)
SELECT id, '1900-01', prawo_emerytury_renty, stopien_niepelnosprawnosci
FROM ubezpieczony
WHERE prawo_emerytury_renty <> '0' OR stopien_niepelnosprawnosci <> '0';

ALTER TABLE ubezpieczony DROP COLUMN prawo_emerytury_renty;
ALTER TABLE ubezpieczony DROP COLUMN stopien_niepelnosprawnosci;

-- Kwota należności określona w umowie zlecenia albo dzieła (art. 30 ust. 1 pkt 5a ustawy o PIT) albo odpowiedź,
-- że w umowie nie jest określona. Oba puste to brak odpowiedzi: wiersze sprzed tej migracji. Ryczałt 12 % nie
-- wybiera wtedy stawki za program; lista odmawia z komunikatem, co uzupełnić.
ALTER TABLE umowa_placowa ADD COLUMN naleznosc_umowy TEXT CHECK (naleznosc_umowy IS NULL OR CAST(naleznosc_umowy AS REAL) > 0);
ALTER TABLE umowa_placowa ADD COLUMN naleznosc_nieokreslona INTEGER NOT NULL DEFAULT 0 CHECK (naleznosc_nieokreslona IN (0, 1));
