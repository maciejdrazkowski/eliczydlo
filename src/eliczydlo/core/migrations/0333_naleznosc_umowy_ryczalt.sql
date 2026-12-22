-- Kwota należności określona w umowie zlecenia albo dzieła (art. 30 ust. 1 pkt 5a ustawy o PIT) albo odpowiedź,
-- że w umowie nie jest określona. Oba puste to brak odpowiedzi: wiersze sprzed tej migracji. Ryczałt 12 % nie
-- wybiera wtedy stawki za program; lista odmawia z komunikatem, co uzupełnić.
ALTER TABLE umowa_placowa ADD COLUMN naleznosc_umowy TEXT CHECK (naleznosc_umowy IS NULL OR CAST(naleznosc_umowy AS REAL) > 0);
ALTER TABLE umowa_placowa ADD COLUMN naleznosc_nieokreslona INTEGER NOT NULL DEFAULT 0 CHECK (naleznosc_nieokreslona IN (0, 1));

-- Pozycja zapisuje, czy poszła ryczałtem 12 % (art. 30 ust. 1 pkt 5a). Zestawienia czytają ten zapis, a nie liczą
-- predykat od nowa, więc zmiana kwoty w umowie po zatwierdzeniu nie przenosi pozycji między PIT-8AR i PIT-4.
ALTER TABLE pozycja_listy_plac ADD COLUMN ryczalt_12 INTEGER NOT NULL DEFAULT 0 CHECK (ryczalt_12 IN (0, 1));

-- Wiersze istniejące dostają regułę, którą program liczył przed tą zmianą: zlecenie albo dzieło, nie ryczałt 20 %
-- nierezydenta, przychód dodatni do progu 200 zł (od 1.01.2022, bez kwoty z umowy), osoba bez umowy o pracę
-- obowiązującej w miesiącu należności. Miesiąc sprzed 2022 r. nie miał reguły w rejestrze, więc zostaje 0.
-- Wiersze robocze i zatwierdzone dostają to samo.
UPDATE pozycja_listy_plac
   SET ryczalt_12 = 1
 WHERE id IN (
    SELECT p.id
      FROM pozycja_listy_plac AS p
      JOIN lista_plac AS l ON l.id = p.lista_plac_id
      JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id
     WHERE u.rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo')
       AND COALESCE(p.podstawa_zaliczki, '') <> 'ryczalt_20'
       AND l.miesiac_naleznosci >= '2022-01'
       AND CAST(p.brutto AS REAL) > 0
       AND CAST(p.brutto AS REAL) <= 200
       AND NOT EXISTS (
            SELECT 1 FROM umowa_placowa AS pr
             WHERE pr.ubezpieczony_id = u.ubezpieczony_id
               AND pr.rodzaj = 'umowa_o_prace'
               AND pr.obowiazuje_od <= date(l.miesiac_naleznosci || '-01', '+1 month', '-1 day')
               AND (pr.obowiazuje_do IS NULL OR pr.obowiazuje_do >= l.miesiac_naleznosci || '-01')
       )
 );
