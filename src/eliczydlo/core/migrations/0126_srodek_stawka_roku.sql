-- Zmiana stawki amortyzacyjnej na jeden rok podatkowy (art. 22i ust. 9 ustawy o PIT,
-- art. 16i ust. 9 ustawy o CIT, DU/2026/1585 art. 1 pkt 9 i art. 2 pkt 8).
--
-- `srodek_trwaly.stawka_amortyzacji_roczna` zostaje stawką bazową składnika. Ta tabela
-- niesie wyjątki: rok, za który stawka jest inna. Stawka z wiersza obowiązuje odpisy
-- całego wskazanego roku; w pozostałych latach liczy się stawka bazowa. Plan odpisów
-- jest liczony z tej tabeli, nie przechowywany, więc zmiana stawki za rok przelicza
-- raty tego roku bez kopiowania ich do bazy.
--
-- `stawka` to TEXT z `Decimal(str)`, jak stawki na `srodek_trwaly`. `podstawa` to
-- klucz współczynnika podwyższenia z rejestru reguł; przy obniżeniu NULL.

CREATE TABLE IF NOT EXISTS srodek_stawka_roku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
    rok INTEGER NOT NULL,
    stawka TEXT NOT NULL,
    podstawa TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (srodek_trwaly_id, rok)
);

CREATE TRIGGER IF NOT EXISTS trg_srodek_stawka_roku_entity_id
AFTER INSERT ON srodek_stawka_roku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE srodek_stawka_roku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
