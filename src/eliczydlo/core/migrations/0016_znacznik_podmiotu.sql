-- Migracja 0016: znacznik podmiotu i koperta kontekstu.
--
-- Topologia multi-podmiot rozstrzygnięta wedle
-- zasady: OSOBNA BAZA NA PODMIOT. `entity_id` nie
-- jest więc kluczem rozdzielającym dane wewnątrz jednej bazy, tylko
-- ZNACZNIKIEM POCHODZENIA wiersza. Ma dwa konkretne zadania:
--
-- 1. Odmowa zapisu do cudzej bazy. Warstwa usług porównuje
--    `Kontekst.entity_id` z wierszem `podmiot` i odmawia przy
--    niezgodności — czyli wtedy, gdy ktoś wskaże plik bazy spółki,
--    pracując w kontekście działalności jednoosobowej. Bez tego
--    pomyłka w ścieżce do bazy kończy się fakturą w cudzej księdze.
-- 2. Rozróżnienie pochodzenia po ewentualnym scaleniu baz. Bez
--    kolumny scalenie byłoby nieodwracalne.
--
-- Kolumna dostaje wartość przez WYZWALACZ AFTER INSERT, nie przez
-- DEFAULT: `DEFAULT` w SQLite przyjmuje wyłącznie literał, a wartość
-- jest różna w każdej instalacji. Wyzwalacz zdejmuje też z osiemnastu
-- miejsc w kodzie obowiązek pamiętania o tej kolumnie — żaden INSERT
-- w programie jej nie wymienia i nie musi.
--
-- Koszt: jeden dodatkowy UPDATE na każdy INSERT. Przy skali tej księgi
-- (kilkadziesiąt zapisów miesięcznie) jest to bez znaczenia, a
-- alternatywa — wpisanie kolumny do osiemnastu instrukcji INSERT —
-- kosztowałaby osiemnaście okazji do pominięcia jej w nowym kodzie.

CREATE TABLE IF NOT EXISTS podmiot (
    -- Dokładnie jeden wiersz: to jest baza JEDNEGO podmiotu.
    id INTEGER PRIMARY KEY CHECK (id = 1),
    -- Identyfikatorem podmiotu jest jego NIP — nie ma drugiego pola z
    -- NIP-em, bo dwa pola o tym samym znaczeniu prędzej czy później
    -- zaczynają się różnić.
    entity_id TEXT NOT NULL UNIQUE,
    nazwa TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Koperta kontekstu w dzienniku zdarzeń: skąd przyszło polecenie
-- (`source`), jakim jednym poleceniem było (`command_id`) i dlaczego
-- (`reason`). Dziennik jest jedynym miejscem, gdzie to ma sens —
-- wiersze księgi opisują stan, a nie okoliczności jego powstania.
ALTER TABLE dziennik_zdarzen ADD COLUMN command_id TEXT;
ALTER TABLE dziennik_zdarzen ADD COLUMN source TEXT;
ALTER TABLE dziennik_zdarzen ADD COLUMN reason TEXT;

CREATE INDEX IF NOT EXISTS idx_dziennik_command_id
    ON dziennik_zdarzen (command_id);

ALTER TABLE dziennik_zdarzen ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_dziennik_zdarzen_entity_id
AFTER INSERT ON dziennik_zdarzen
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dziennik_zdarzen
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE faktura_sprzedazy ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_faktura_sprzedazy_entity_id
AFTER INSERT ON faktura_sprzedazy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_sprzedazy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE faktura_zakupu ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_faktura_zakupu_entity_id
AFTER INSERT ON faktura_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE jpk_v7m_deklaracja ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_jpk_v7m_deklaracja_entity_id
AFTER INSERT ON jpk_v7m_deklaracja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_v7m_deklaracja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE jpk_v7m_wysylka ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_jpk_v7m_wysylka_entity_id
AFTER INSERT ON jpk_v7m_wysylka
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_v7m_wysylka
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE kontrahenci_cache ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_kontrahenci_cache_entity_id
AFTER INSERT ON kontrahenci_cache
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE kontrahenci_cache
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE kpir_wpis ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_kpir_wpis_entity_id
AFTER INSERT ON kpir_wpis
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE kpir_wpis
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE ksef_stan_pobierania ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_ksef_stan_pobierania_entity_id
AFTER INSERT ON ksef_stan_pobierania
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ksef_stan_pobierania
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE odpis_amortyzacyjny ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_odpis_amortyzacyjny_entity_id
AFTER INSERT ON odpis_amortyzacyjny
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE odpis_amortyzacyjny
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE pozycja_faktury_sprzedazy ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_pozycja_faktury_sprzedazy_entity_id
AFTER INSERT ON pozycja_faktury_sprzedazy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pozycja_faktury_sprzedazy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE proba_wysylki_jpk ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_proba_wysylki_jpk_entity_id
AFTER INSERT ON proba_wysylki_jpk
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE proba_wysylki_jpk
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE proba_wysylki_ksef ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_proba_wysylki_ksef_entity_id
AFTER INSERT ON proba_wysylki_ksef
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE proba_wysylki_ksef
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_sprzedaz_entity_id
AFTER INSERT ON rejestr_vat_sprzedaz
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_sprzedaz
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE rejestr_vat_zakup ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_zakup_entity_id
AFTER INSERT ON rejestr_vat_zakup
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_zakup
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE remanent ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_remanent_entity_id
AFTER INSERT ON remanent
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE remanent
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE srodek_trwaly ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_srodek_trwaly_entity_id
AFTER INSERT ON srodek_trwaly
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE srodek_trwaly
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE wplata ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_wplata_entity_id
AFTER INSERT ON wplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE wyciag_pozycja ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_entity_id
AFTER INSERT ON wyciag_pozycja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyciag_pozycja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE zamkniecie_miesiaca ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_zamkniecie_miesiaca_entity_id
AFTER INSERT ON zamkniecie_miesiaca
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zamkniecie_miesiaca
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE zamkniecie_roku ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_zamkniecie_roku_entity_id
AFTER INSERT ON zamkniecie_roku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zamkniecie_roku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
