-- Dane z art. 36 ust. 10 ustawy o systemie ubezpieczeń społecznych, których blok IV zgłoszenia ZUA i ZZA
-- (`t_DEOZ` w kedu_5_7.xsd) niesie, a kartoteka dotąd nie miała: nazwisko rodowe (IV p2) i obywatelstwo
-- (IV p3). Płeć (IV p4) program czyta z PESEL-u, więc kolumny na nią nie ma.
--
-- Dla osób dodanych przed tą migracją obie kolumny są puste. Zgłoszenie bez nich odmawia z nazwą pola,
-- nie wpisuje wartości zastępczej.
ALTER TABLE ubezpieczony ADD COLUMN nazwisko_rodowe TEXT
    CHECK (nazwisko_rodowe IS NULL OR (trim(nazwisko_rodowe) <> '' AND length(nazwisko_rodowe) <= 31));

ALTER TABLE ubezpieczony ADD COLUMN obywatelstwo TEXT
    CHECK (obywatelstwo IS NULL OR (trim(obywatelstwo) <> '' AND length(obywatelstwo) <= 22));
