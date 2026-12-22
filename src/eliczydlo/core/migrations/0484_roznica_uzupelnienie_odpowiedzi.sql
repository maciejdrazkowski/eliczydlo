-- Migracja 0484: uzupełnienie charakteru przychodu niepodatkowego i roku ujęcia kosztu spoza ksiąg
-- w wierszach ewidencji różnic sprzed migracji 0336.
--
-- 0336 dodała `charakter` i `rok_ujecia_w_ksiegach`. Wiersze zapisane wcześniej mają w nich NULL, a program
-- nie zna ich odpowiedzi: generator JPK_KR_PD nie może więc sam wybrać pola K_1 albo K_2 ani K_6 albo K_8.
-- Przy przychodzie niepodatkowym NULL w `charakter` znaczy zawsze wiersz sprzed rozróżnienia, bo nowy
-- wiersz bez charakteru nie zapisze się. Przy kosztach NULL w `rok_ujecia_w_ksiegach` znaczy też koszt
-- nieujęty w księgach (K_8), który nowy wiersz zapisuje celowo, więc sam NULL nie wystarcza. Znacznik
-- `wymaga_odpowiedzi` odróżnia wiersze, na których pytanie nigdy nie padło. Ustawia go tylko ta migracja;
-- program go nie zmienia, a odpowiedź tylko wypełnia kolumnę, której NULL był pytaniem.
--
-- Okres zamknięty nie przyjmuje zmian w ewidencji (migracja 0037), bo jego dochód mógł już wejść do zeznania.
-- Odpowiedź na pytanie o charakter albo rok trzeba jednak móc dopisać także po zamknięciu, bo bez niej plik
-- za ten okres nie powstanie. Wyzwalacz z 0037 zostaje zastąpiony: w zamkniętym okresie wiersz zmienia się
-- tylko przez wpisanie charakteru albo roku w miejsce NULL, przy niezmienionych pozostałych kolumnach, w tym
-- kwocie i znaczniku. Odpowiedź, która już jest, nie zmienia się nawet na tę samą wartość.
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
    AND NEW.wymaga_odpowiedzi IS OLD.wymaga_odpowiedzi
    AND (OLD.charakter IS NULL OR NEW.charakter IS OLD.charakter)
    AND (OLD.rok_ujecia_w_ksiegach IS NULL OR NEW.rok_ujecia_w_ksiegach IS OLD.rok_ujecia_w_ksiegach)
    AND (NEW.charakter IS NOT OLD.charakter OR NEW.rok_ujecia_w_ksiegach IS NOT OLD.rok_ujecia_w_ksiegach)
    AND (NEW.charakter IS NULL OR OLD.rodzaj = 'przychod_niepodatkowy')
    AND (NEW.rok_ujecia_w_ksiegach IS NULL OR OLD.rodzaj = 'koszt_podatkowy_spoza_ksiag')
 )
BEGIN
    SELECT RAISE(ABORT,
        'Okres obrotowy jest zamknięty — ewidencji różnic podatkowych nie zmienia się w nim, poza uzupełnieniem brakującego charakteru albo roku ujęcia.');
END;
