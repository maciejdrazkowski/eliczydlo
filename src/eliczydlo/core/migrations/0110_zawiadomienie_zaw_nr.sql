-- Migracja 0110: zawiadomienia ZAW-NR (art. 117ba § 3 pkt 2 Ordynacji
-- podatkowej, art. 22p ust. 4 pkt 1 ustawy o PIT w brzmieniu do 31.12.2026).
--
-- Zawiadomienie składa podatnik, który zapłacił przelewem na rachunek spoza
-- wykazu MF, w terminie 7 dni od zlecenia przelewu. Przywraca ono koszt
-- (faktura sprzed 1.01.2027) i zdejmuje odpowiedzialność solidarną. Bez
-- zapisu program nie wie, że zawiadomienie złożono, i przy każdej takiej
-- zapłacie wykluczałby koszt, mimo że został przywrócony.
--
-- Wiersz jest faktem o złożeniu zawiadomienia dla pary (NIP, rachunek).
-- Powiązanie z konkretną zapłatą liczy się przy ocenie kosztu, na podstawie
-- daty zlecenia przelewu.

CREATE TABLE IF NOT EXISTS zawiadomienie_zaw_nr (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nip TEXT NOT NULL,                      -- NIP kontrahenta, któremu zapłacono
    rachunek_znormalizowany TEXT NOT NULL,  -- same cyfry, jak w weryfikacja_rachunku
    data_zlozenia TEXT NOT NULL,            -- 'YYYY-MM-DD'
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_zawiadomienie_zaw_nr_rachunek
    ON zawiadomienie_zaw_nr (nip, rachunek_znormalizowany, data_zlozenia);

-- Znacznik podmiotu jak w migracji 0016 i 0018: bez niego tabela wypadnie
-- z mechanizmu, który pilnuje `test_kazda_tabela_biznesowa_ma_znacznik_podmiotu`.
CREATE TRIGGER IF NOT EXISTS trg_zawiadomienie_zaw_nr_entity_id
AFTER INSERT ON zawiadomienie_zaw_nr
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zawiadomienie_zaw_nr
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
