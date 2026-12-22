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
