-- Identyfikator zbiorczy KSeF (art. 108g ust. 1 ustawy o VAT): przelew za kilka faktur
-- ustrukturyzowanych niesie w tytule numer KSeF każdej faktury albo identyfikator zbiorczy
-- nadany przez KSeF. Sprzedawca generuje identyfikator dla swoich faktur, a nabywca czyta
-- go z API. Tytuł wolno złożyć z identyfikatora tylko wtedy, gdy obejmuje dokładnie te
-- faktury, które się płaci, więc zapisujemy wszystkich członków identyfikatora, a nie tylko
-- jego numer.
-- Znacznik podmiotu jak w pozostałych tabelach biznesowych (migracja 0016): wiersz
-- opisuje faktury konkretnego podmiotu, więc po scaleniu baz musi być wiadomo, czyj jest.
CREATE TABLE IF NOT EXISTS ksef_identyfikator_zbiorczy (
    identyfikator TEXT NOT NULL CHECK (length(identyfikator) = 35),
    nr_ksef TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (identyfikator, nr_ksef)
);

CREATE INDEX IF NOT EXISTS ix_ksef_identyfikator_zbiorczy_nr_ksef
    ON ksef_identyfikator_zbiorczy (nr_ksef);

CREATE TRIGGER IF NOT EXISTS trg_ksef_identyfikator_zbiorczy_entity_id
AFTER INSERT ON ksef_identyfikator_zbiorczy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ksef_identyfikator_zbiorczy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Dzień ostatniego sprawdzenia identyfikatorów w KSeF dla faktury zakupu. NULL znaczy, że
-- jeszcze nie sprawdzono. Większość faktur nie ma identyfikatora, więc brak wpisu w
-- `ksef_identyfikator_zbiorczy` przy wypełnionej dacie to zwykły wynik, nie błąd.
ALTER TABLE faktura_zakupu ADD COLUMN zbiorcze_sprawdzono TEXT;
