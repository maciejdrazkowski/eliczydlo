-- Migracja 0353 (gałąź W53): wyzwalacze UPDATE dla rozliczeń rozrachunków.
--
-- Migracja 0034 pilnuje konta, kierunku i statusu dekretu zapisu rozliczającego tylko przy
-- INSERT. Ręczny UPDATE, który przepina istniejące rozliczenie na wpłatę z dekretu roboczego
-- albo z innego konta, przechodził bez odmowy. Te dwa wyzwalacze mają tę samą treść co
-- odpowiednie wyzwalacze INSERT z 0034, tylko dla kolumn, które mogą zmienić zapis rozliczający.

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_tylko_z_ksiag_update
BEFORE UPDATE OF zapis_id ON rozliczenie_rozrachunku
WHEN NOT EXISTS (
    SELECT 1
      FROM zapis AS z
      JOIN dekret AS d ON d.id = z.dekret_id
     WHERE z.id = NEW.zapis_id
       AND d.status IN ('zatwierdzony', 'stornowany')
)
BEGIN
    SELECT RAISE(ABORT,
        'Rozrachunek rozlicza się wyłącznie zapisem z dekretu ZATWIERDZONEGO. Wpłata zaksięgowana dekretem roboczym jeszcze nie weszła do ksiąg, więc nie może niczego z nich zdjąć.');
END;

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_konto_i_kierunek_update
BEFORE UPDATE OF zapis_id, rozrachunek_id ON rozliczenie_rozrachunku
WHEN NOT EXISTS (
    SELECT 1
      FROM rozrachunek AS r
      JOIN zapis AS zo ON zo.id = r.zapis_id
      JOIN zapis AS zz ON zz.id = NEW.zapis_id
     WHERE r.id = NEW.rozrachunek_id
       AND zz.konto_numer = zo.konto_numer
       AND (CASE zo.strona WHEN 'Wn' THEN zo.kwota_grosze ELSE -zo.kwota_grosze END)
         * (CASE zz.strona WHEN 'Wn' THEN zz.kwota_grosze ELSE -zz.kwota_grosze END) < 0
)
BEGIN
    SELECT RAISE(ABORT,
        'Zapis rozliczający musi stać na tym samym koncie rozrachunkowym co zapis otwierający i działać w przeciwnym kierunku (wpłata po drugiej stronie albo storno czerwone po tej samej). Zapis z innego konta albo działający w tę samą stronę nie zdejmuje długu, tylko go podwaja.');
END;
