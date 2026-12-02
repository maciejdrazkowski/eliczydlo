-- Migracja 0018: dowody sprawdzenia rachunku w wykazie MF.
--
-- Zapłata za jednorazową transakcję o wartości ≥ 15 000 zł na rachunek
-- spoza wykazu MF wyklucza wydatek z kosztów uzyskania przychodu
-- (art. 22p ust. 1 ustawy o PIT), a przy transakcji z VAT dokłada
-- odpowiedzialność solidarną za podatek dostawcy (art. 117ba Ordynacji
-- podatkowej). Ratunkiem jest zawiadomienie ZAW-NR złożone w ciągu
-- 7 dni od dnia zlecenia przelewu.
--
-- Wykaz jest stanem NA DANY DZIEŃ i zmienia się w czasie, więc samo
-- „sprawdziłem kiedyś" nic nie znaczy. Znaczenie ma `request_id`
-- zwrócony przez API Ministerstwa Finansów: to on jest dowodem, że
-- zapytanie padło tego dnia i o ten rachunek. Dlatego tabela trzyma go
-- jako pole obowiązkowe przy odpowiedzi rozstrzygającej, a nie jako
-- dane techniczne w logu, który nikt nie archiwizuje.
--
-- `przypisany` ma TRZY stany, nie dwa:
--   1  — rachunek w wykazie, zapłata bezpieczna,
--   0  — rachunku nie ma w wykazie, potrzebny inny rachunek albo ZAW-NR,
--   NULL — nie udało się zapytać (awaria sieci, błąd API).
-- Trzeci stan istnieje po to, żeby awarii nie dało się pomylić z
-- odpowiedzią odmowną: pierwsze wymaga ponowienia, drugie decyzji.
--
-- `faktura_zakupu_id` jest opcjonalne: sprawdzenie bywa robione zanim
-- faktura trafi do bazy (kontrahent podaje numer rachunku wcześniej).

CREATE TABLE IF NOT EXISTS weryfikacja_rachunku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nip TEXT NOT NULL,
    rachunek TEXT NOT NULL,                 -- tak, jak podał człowiek
    rachunek_znormalizowany TEXT NOT NULL,  -- same cyfry, klucz porównań
    data_sprawdzenia TEXT NOT NULL,         -- 'YYYY-MM-DD', dzień zlecenia przelewu
    przypisany INTEGER CHECK (przypisany IN (0, 1)),
    request_id TEXT,
    request_datetime TEXT,
    blad TEXT,
    faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
    kwota_transakcji TEXT,                  -- brutto, gdy sprawdzenie dotyczy konkretnej faktury
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_weryfikacja_rachunku_nip
    ON weryfikacja_rachunku (nip, rachunek_znormalizowany, data_sprawdzenia);

CREATE INDEX IF NOT EXISTS idx_weryfikacja_rachunku_faktura
    ON weryfikacja_rachunku (faktura_zakupu_id);

-- Znacznik podmiotu jak w migracji 0016 — nowa tabela musi wejść do tego
-- samego mechanizmu, inaczej wypadnie z niego po cichu (pilnuje tego
-- `test_core_podmiot.py::test_kazda_tabela_biznesowa_ma_znacznik_podmiotu`).
CREATE TRIGGER IF NOT EXISTS trg_weryfikacja_rachunku_entity_id
AFTER INSERT ON weryfikacja_rachunku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE weryfikacja_rachunku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
