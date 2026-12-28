-- Kwota sprzedaży WSTO i TBE spoza faktur programu (paragony, sprzedaż w poprzednim programie) dla progu OSS
-- (art. 22a ust. 1 pkt 3 ustawy o VAT). Wpisuje ją człowiek: program tej sprzedaży nie widzi, więc jej nie zgaduje.
-- Kwota w złotych obejmuje sprzedaż roku od 1 stycznia do `do_dnia` włącznie. Brak wpisu na rok znaczy, że próg
-- nie dolicza nic. Zapis idzie przez `uslugi.oss.zapisz_kwote_spoza_faktur`, który zostawia ślad w dzienniku.

CREATE TABLE oss_kwota_spoza_faktur (
    rok INTEGER PRIMARY KEY CHECK (rok BETWEEN 2000 AND 2999),
    kwota TEXT NOT NULL CHECK (CAST(kwota AS REAL) >= 0),
    do_dnia TEXT NOT NULL,
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    -- `IS`, nie `=`: dla daty spoza kalendarza date() daje NULL, a CHECK z wynikiem NULL przepuszcza wiersz.
    CHECK (date(do_dnia) IS do_dnia AND substr(do_dnia, 1, 4) = printf('%04d', rok))
);

CREATE TRIGGER trg_oss_kwota_spoza_faktur_entity_id
AFTER INSERT ON oss_kwota_spoza_faktur
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE oss_kwota_spoza_faktur
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
