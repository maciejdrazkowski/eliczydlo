-- Ewidencję różnic podatkowych zamyka złożony CIT-8 za rok okresu, a nie pieczęć okresu. Okres obrotowy może
-- być zamknięty (pieczęć dotyczy dekretów i ksiąg), a różnice nadal wchodzą do zeznania, dopóki CIT-8 za rok
-- nie jest złożony. Warunek jest ten sam co `zlozenia.model.WARUNEK_CIT8`: rodzaj CIT8, rok okresu z rejestru
-- złożeń to rok początku okresu (`RRRR`), status inny niż odrzucone.
--
-- Wyjątki uzupełnienia brakującej odpowiedzi z 0484 zostają: po złożeniu CIT-8 nadal wolno dopisać charakter,
-- rok ujęcia albo nieujęcie kosztu, bo to odpowiedź człowieka, a nie zmiana kwoty.

DROP TRIGGER IF EXISTS trg_roznica_podatkowa_nie_w_zamknietym_insert;
DROP TRIGGER IF EXISTS trg_roznica_podatkowa_nie_w_zamknietym_update;
DROP TRIGGER IF EXISTS trg_roznica_podatkowa_nie_w_zamknietym_delete;

CREATE TRIGGER trg_roznica_podatkowa_nie_w_zamknietym_insert
BEFORE INSERT ON roznica_podatkowa
WHEN EXISTS (
    SELECT 1
      FROM v_zlozenie z
      JOIN okres_obrotowy o ON o.id = NEW.okres_id
     WHERE upper(replace(replace(replace(z.rodzaj, ' ', ''), '-', ''), '_', '')) = 'CIT8'
       AND z.okres = substr(o.data_od, 1, 4)
       AND z.status <> 'odrzucone'
)
BEGIN
    SELECT RAISE(ABORT,
        'Za rok tego okresu złożono CIT-8: ewidencji różnic podatkowych już się nie zmienia.');
END;

CREATE TRIGGER trg_roznica_podatkowa_nie_w_zamknietym_update
BEFORE UPDATE ON roznica_podatkowa
WHEN EXISTS (
    SELECT 1
      FROM v_zlozenie z
      JOIN okres_obrotowy o ON o.id = OLD.okres_id
     WHERE upper(replace(replace(replace(z.rodzaj, ' ', ''), '-', ''), '_', '')) = 'CIT8'
       AND z.okres = substr(o.data_od, 1, 4)
       AND z.status <> 'odrzucone'
)
 AND NOT (
    NEW.id IS OLD.id
    AND NEW.okres_id IS OLD.okres_id
    AND NEW.data_ujecia IS OLD.data_ujecia
    AND NEW.rodzaj IS OLD.rodzaj
    AND NEW.kwota_grosze IS OLD.kwota_grosze
    AND NEW.opis IS OLD.opis
    AND NEW.podstawa_prawna IS OLD.podstawa_prawna
    AND NEW.dekret_id IS OLD.dekret_id
    AND NEW.utworzono IS OLD.utworzono
    AND NEW.entity_id IS OLD.entity_id
    AND (
        -- (1) charakter przychodu w miejsce NULL
        (OLD.rodzaj = 'przychod_niepodatkowy'
            AND OLD.wymaga_odpowiedzi = 1
            AND OLD.charakter IS NULL
            AND NEW.charakter IS NOT NULL
            AND NEW.rok_ujecia_w_ksiegach IS OLD.rok_ujecia_w_ksiegach
            AND NEW.wymaga_odpowiedzi IS OLD.wymaga_odpowiedzi)
        -- (2) rok ujęcia kosztu w miejsce NULL
        OR (OLD.rodzaj = 'koszt_podatkowy_spoza_ksiag'
            AND OLD.wymaga_odpowiedzi = 1
            AND OLD.rok_ujecia_w_ksiegach IS NULL
            AND NEW.rok_ujecia_w_ksiegach IS NOT NULL
            AND NEW.charakter IS OLD.charakter
            AND NEW.wymaga_odpowiedzi IS OLD.wymaga_odpowiedzi)
        -- (3) koszt z pytaniem przechodzi na „nieujęty w księgach”: znacznik 1 na 0, rok i charakter NULL
        OR (OLD.rodzaj = 'koszt_podatkowy_spoza_ksiag'
            AND OLD.wymaga_odpowiedzi = 1
            AND OLD.rok_ujecia_w_ksiegach IS NULL
            AND OLD.charakter IS NULL
            AND NEW.rok_ujecia_w_ksiegach IS NULL
            AND NEW.charakter IS NULL
            AND NEW.wymaga_odpowiedzi = 0)
    )
)
BEGIN
    SELECT RAISE(ABORT,
        'Za rok tego okresu złożono CIT-8: ewidencji różnic podatkowych już się nie zmienia, poza uzupełnieniem brakującej odpowiedzi (charakter, rok ujęcia albo nieujęcie kosztu w księgach).');
END;

CREATE TRIGGER trg_roznica_podatkowa_nie_w_zamknietym_delete
BEFORE DELETE ON roznica_podatkowa
WHEN EXISTS (
    SELECT 1
      FROM v_zlozenie z
      JOIN okres_obrotowy o ON o.id = OLD.okres_id
     WHERE upper(replace(replace(replace(z.rodzaj, ' ', ''), '-', ''), '_', '')) = 'CIT8'
       AND z.okres = substr(o.data_od, 1, 4)
       AND z.status <> 'odrzucone'
)
BEGIN
    SELECT RAISE(ABORT,
        'Za rok tego okresu złożono CIT-8: ewidencji różnic podatkowych już się nie zmienia.');
END;
