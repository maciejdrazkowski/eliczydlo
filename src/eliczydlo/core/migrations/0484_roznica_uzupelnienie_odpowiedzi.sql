-- Wiersz ewidencji różnic sprzed migracji 0336 nie ma charakteru (przychód niepodatkowy) ani roku ujęcia
-- w księgach (koszt spoza ksiąg), bo tych kolumn wtedy nie było. Przy kosztach NULL w `rok_ujecia_w_ksiegach`
-- znaczy też koszt nieujęty w księgach (K_8), który nowy wiersz zapisuje celowo, więc sam NULL nie wystarcza.
-- Znacznik `wymaga_odpowiedzi` odróżnia wiersze, na których pytanie padło i czeka na odpowiedź.
--
-- Odpowiedź na takie pytanie jest jedna z trzech:
--   * przychód: charakter „trwaly” (K_1) albo „przejsciowy” (K_2);
--   * koszt: rok ujęcia w księgach lat ubiegłych (K_6);
--   * koszt: „nieujęty w księgach” (K_8). Zdejmuje znacznik i zostawia rok NULL.
-- Migracja ustawia znacznik tylko przez backfill. Program zmienia go wyłącznie przy odpowiedzi „nieujęty”
-- (z 1 na 0), a odpowiedź o charakter albo rok wypełnia kolumnę i znacznik zostaje.
--
-- Okres zamknięty nie przyjmuje zmian w ewidencji (migracja 0037), bo jego dochód mógł już wejść do zeznania.
-- Odpowiedź trzeba jednak móc dopisać także po zamknięciu, bo bez niej plik za ten okres nie powstanie.
-- Wyzwalacz z 0037 zostaje zastąpiony. W zamkniętym okresie przepuszcza wyłącznie:
--   (1) charakter przychodu w miejsce NULL, przy wierszu z pytaniem (znacznik 1) i niezmienionym roku;
--   (2) rok ujęcia kosztu w miejsce NULL, przy wierszu z pytaniem (znacznik 1) i niezmienionym charakterze;
--   (3) koszt z pytaniem (znacznik 1, rok NULL) przechodzi na „nieujęty”: znacznik 0, rok NULL.
-- Wszystko inne odmawia, w tym zmiana kwoty, znacznika 0 na 1, zmiana odpowiedzi, która już jest (także na tę
-- samą wartość), i dopisanie roku do wiersza „nieujęty”. Tak wiersz bez pytania (np. nowy koszt K_8) nie
-- zmieni się po zamknięciu w koszt z rokiem.
--
-- Wyzwalacz z 0037 odmawia każdego UPDATE w zamkniętym okresie, więc na czas backfillu znika, a potem wraca
-- w nowej postaci. Backfill zmienia wyłącznie znacznik.

DROP TRIGGER IF EXISTS trg_roznica_podatkowa_nie_w_zamknietym_update;

ALTER TABLE roznica_podatkowa ADD COLUMN wymaga_odpowiedzi INTEGER NOT NULL DEFAULT 0
    CHECK (wymaga_odpowiedzi IN (0, 1));

UPDATE roznica_podatkowa
   SET wymaga_odpowiedzi = 1
 WHERE (rodzaj = 'przychod_niepodatkowy' AND charakter IS NULL)
    OR (rodzaj = 'koszt_podatkowy_spoza_ksiag' AND rok_ujecia_w_ksiegach IS NULL);

CREATE TRIGGER IF NOT EXISTS trg_roznica_podatkowa_nie_w_zamknietym_update
BEFORE UPDATE ON roznica_podatkowa
WHEN EXISTS (SELECT 1 FROM zamkniecie_okresu WHERE okres_id = OLD.okres_id)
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
        'Okres obrotowy jest zamknięty: ewidencji różnic podatkowych nie zmienia się w nim, poza uzupełnieniem brakującej odpowiedzi (charakter, rok ujęcia albo nieujęcie kosztu w księgach).');
END;
