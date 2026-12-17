-- Rejestr kontroli i postępowań podatkowych wpisywany przez człowieka.
--
-- Art. 81b § 1 pkt 1 Ordynacji podatkowej: prawo do skorygowania deklaracji
-- zawiesza się na czas postępowania albo kontroli w zakresie, którego dotyczą.
-- Program nie ma skąd wiedzieć o kontroli urzędu, więc dane wpisuje człowiek
-- (organ, podatek, okresy, daty). Korekta złożona w tym czasie nie wywołuje
-- skutków prawnych (§ 2), więc program takiej korekty nie przyjmuje.
--
-- Zakres to podatek (VAT, PIT, CIT) i okresy w postaci RRRR-MM od-do. Deklaracja
-- objęta jest zakresem, gdy jej okres przecina okres wpisu. Miesięczny JPK to
-- jeden okres, kwartalny trzy, roczne zeznanie dwanaście.
--
-- Po zakończeniu kontroli prawo wraca (§ 1 pkt 2 lit. a). Po postępowaniu prawo
-- wraca, chyba że zakończyła je decyzja określająca zobowiązanie: wtedy w jej
-- zakresie nie wraca wcale (§ 1 pkt 2 lit. b). Flaga `decyzja` niesie tę
-- odpowiedź, bo program nie czyta treści decyzji.
--
-- Rodzaj `postepowanie_119g` to postępowanie w sprawie unikania opodatkowania
-- (art. 119g). Korekta w nim przechodzi tylko w 14 dniach od doręczenia
-- zawiadomienia z art. 200 § 3 (art. 81b § 1a), więc ten rodzaj niesie datę
-- doręczenia. Bez niej program nie wie, czy termin trwa, i nie zgaduje.
CREATE TABLE IF NOT EXISTS postepowanie_podatkowe (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('kontrola', 'postepowanie', 'postepowanie_119g')),
    organ TEXT NOT NULL CHECK (length(trim(organ)) > 0),
    podatek TEXT NOT NULL CHECK (podatek IN ('VAT', 'PIT', 'CIT')),
    okres_od TEXT NOT NULL CHECK (length(okres_od) = 7),
    okres_do TEXT NOT NULL CHECK (length(okres_do) = 7 AND okres_do >= okres_od),
    data_wszczecia TEXT NOT NULL CHECK (length(data_wszczecia) = 10),
    data_zakonczenia TEXT CHECK (data_zakonczenia IS NULL OR length(data_zakonczenia) = 10),
    decyzja INTEGER NOT NULL DEFAULT 0 CHECK (decyzja IN (0, 1)),
    data_doreczenia_zawiadomienia TEXT CHECK (
        data_doreczenia_zawiadomienia IS NULL OR length(data_doreczenia_zawiadomienia) = 10
    ),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (data_zakonczenia IS NULL OR data_zakonczenia >= data_wszczecia),
    -- Data doręczenia zawiadomienia dotyczy tylko postępowania z art. 119g.
    CHECK (data_doreczenia_zawiadomienia IS NULL OR rodzaj = 'postepowanie_119g'),
    -- Decyzja określa zobowiązanie tylko po postępowaniu, które się skończyło.
    CHECK (decyzja = 0 OR (rodzaj IN ('postepowanie', 'postepowanie_119g') AND data_zakonczenia IS NOT NULL))
);

CREATE TRIGGER IF NOT EXISTS trg_postepowanie_podatkowe_entity_id
AFTER INSERT ON postepowanie_podatkowe
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE postepowanie_podatkowe
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
