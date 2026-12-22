-- Migracja 0341: cena pozycji ze stawką krajową (netto albo brutto) i zwolnienie z FP i FGŚP przy umowie o pracę.
-- Zmiana tabeli nabyć z UE (kilka stawek i korekta) jest w 0476, bo 0356 i 0452 przebudowują i rozszerzają tę tabelę.

BEGIN;

-- Cena pozycji wywozu z ręcznie wpisaną stawką krajową: netto albo brutto (art. 29a ust. 1 i 6 pkt 1 ustawy o VAT).
-- Stare wiersze z 0285 powstały bez tego pytania (program zakładał netto), więc wracają do potwierdzenia:
-- dostawa nie wchodzi do JPK, dopóki stawka nie zostanie wpisana ponownie z ceną.
ALTER TABLE stawka_krajowa_pozycji ADD COLUMN cena_brutto INTEGER NOT NULL DEFAULT 0 CHECK (cena_brutto IN (0, 1));

UPDATE stawka_krajowa_pozycji SET do_potwierdzenia = 1;

-- Zwolnienie z FP i FGŚP (art. 263 ustawy o rynku pracy i art. 9a ustawy o ochronie roszczeń pracowniczych,
-- art. 262 ust. 1 i art. 9b ust. 1, art. 262 ust. 2 i art. 9c): tylko umowa o pracę. Rodzaj i data idą razem;
-- tę parę pilnuje kartoteka (ALTER nie może sprawdzać kolumny dopisywanej w następnym kroku).
ALTER TABLE umowa_placowa ADD COLUMN zwolnienie_fp TEXT
    CHECK (zwolnienie_fp IS NULL
           OR (rodzaj = 'umowa_o_prace'
               AND zwolnienie_fp IN ('powrot_z_urlopu', 'bezrobotny_50', 'bezrobotny_do_30')));
ALTER TABLE umowa_placowa ADD COLUMN zwolnienie_fp_data TEXT
    CHECK (zwolnienie_fp_data IS NULL OR date(zwolnienie_fp_data) IS zwolnienie_fp_data);

COMMIT;
