-- Migracja 0050: faktura zakupu spoza KSeF od zagranicznego usługodawcy
-- (import usług).
--
-- POWÓD. Dostawca Alfa Ireland i Dostawca Beta wystawiają faktury poza KSeF, a
-- program przyjmował faktury zakupu wyłącznie z KSeF (`ksef/pull.py`).
-- Usługa od podatnika z innego kraju, świadczona na rzecz firmy, to import
-- usług: miejsce świadczenia w Polsce (art. 28b ust. 1 ustawy o VAT),
-- podatnikiem jest nabywca (art. 17 ust. 1 pkt 4). Rejestr VAT i JPK_V7M
-- wykazują ją po obu stronach (sprzedaż K_27/K_28 albo K_29/K_30, zakup
-- K_42/K_43), a koszt w KPiR liczy się w złotych po kursie NBP.
--
-- WIERSZ TEJ FAKTURY JEST WIERSZEM `faktura_zakupu`, NIE OSOBNĄ TABELĄ.
-- Ten sam powód co przy korekcie sprzedaży (migracja 0041): faktura zakupu
-- ma już klucze obce z `rejestr_vat_zakup` (NOT NULL UNIQUE), z
-- `pominiecie_faktury_zakupu` i `wyciag_pozycja`, wpis KPiR o
-- `zrodlo_typ = 'faktura_zakupu'`, status księgowania i ekran z listą.
-- Osobna tabela wymagałaby przebudowy `kpir_wpis` (CHECK na `zrodlo_typ`)
-- i `rejestr_vat_zakup`, czyli przebudowy trzech tabel z dziećmi. Zamiast
-- tego dochodzą kolumny (ALTER, bez przebudowy) i jedna nowa tabela
-- rejestru sprzedażowej strony importu.
--
-- Kolumny `nr_ksef` (NOT NULL UNIQUE), `data_przyjecia_ksef`,
-- `data_nadania_numeru`, `data_trwalego_zapisu` i `sciezka_xml` zostają
-- NOT NULL, bo zmiana tego wymaga przebudowy tabeli. Dla `zrodlo =
-- 'poza_ksef'` program wpisuje tam: `nr_ksef` = 'POZA-KSEF/<numer VAT
-- dostawcy>/<numer faktury>' (daje UNIQUE, czyli odmowę drugiego wpisu tej
-- samej faktury), trzy daty = data wystawienia, `sciezka_xml` = ''. Te
-- wartości NIE są danymi z KSeF i nigdzie nie idą do urzędu: kolumna
-- `zrodlo` jest znacznikiem, który je odróżnia.
--
-- NOWE KOLUMNY `faktura_zakupu` (kwoty jako TEXT/Decimal, nigdy REAL):
--   * `zrodlo`            — 'ksef' (wszystko dotychczasowe) albo 'poza_ksef';
--   * `kraj_dostawcy`     — kod ISO 3166 usługodawcy (np. 'IE', 'US');
--   * `dostawca_nr_vat`   — numer VAT / identyfikacyjny dostawcy tak, jak
--                           stoi na fakturze (np. 'IE1234567FA');
--   * `kurs_nbp`          — kurs średni NBP tabeli A z ostatniego dnia
--                           roboty przed dniem wystawienia (podaje
--                           użytkownik; NULL dla faktury w PLN);
--   * `tabela_nbp`        — numer tabeli kursów, np. '173/A/NBP/2026';
--   * `data_zaplaty`      — dzień zapłaty (obowiązek podatkowy z art. 19a
--                           ust. 8 liczony od zapłaty; wersja programu
--                           przyjmuje wyłącznie datę równą wystawieniu);
--   * `netto_pln`         — podstawa opodatkowania i koszt w złotych;
--   * `vat_obcy_pln`      — polski VAT wykazany na fakturze przez zagraniczną
--                           firmę, w złotych (nieodliczalny: art. 88 ust. 3a
--                           pkt 7);
--   * `vat_obcy_do_kosztow` — wybór użytkownika, czy ten VAT wchodzi do
--                           kosztów PIT (art. 23 ust. 1 pkt 43 lit. a tiret
--                           drugie): 1 tak, 0 nie, NULL gdy VAT nie dotyczy;
--   * `podatek_import_pln` — VAT należny z importu usług (23% podstawy), ta
--                           sama kwota jest naliczonym w K_43.
-- `netto`, `vat`, `brutto` zostają w walucie faktury (`waluta`).
--
-- `rejestr_vat_zakup`: `kod_kraju_tin` (KodKrajuNadaniaTIN) i `bfk` (dowód
-- „faktura elektroniczna lub w postaci papierowej" zamiast OFF, które
-- oznacza fakturę KSeF bez numeru).
--
-- `rejestr_vat_import_uslug`: strona SPRZEDAŻOWA importu usług w JPK_V7M
-- (SprzedazWiersz z K_27/K_28 albo K_29/K_30). Jeden wiersz na fakturę
-- zakupu. Znacznik podmiotu jak w migracji 0016.

BEGIN;

ALTER TABLE faktura_zakupu ADD COLUMN zrodlo TEXT NOT NULL DEFAULT 'ksef'
    CHECK (zrodlo IN ('ksef', 'poza_ksef'));
ALTER TABLE faktura_zakupu ADD COLUMN kraj_dostawcy TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN dostawca_nr_vat TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN kurs_nbp TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN tabela_nbp TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN data_zaplaty TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN netto_pln TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN vat_obcy_pln TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN vat_obcy_do_kosztow INTEGER
    CHECK (vat_obcy_do_kosztow IS NULL OR vat_obcy_do_kosztow IN (0, 1));
ALTER TABLE faktura_zakupu ADD COLUMN podatek_import_pln TEXT;

ALTER TABLE rejestr_vat_zakup ADD COLUMN kod_kraju_tin TEXT;
ALTER TABLE rejestr_vat_zakup ADD COLUMN bfk INTEGER NOT NULL DEFAULT 0
    CHECK (bfk IN (0, 1));

CREATE TABLE rejestr_vat_import_uslug (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                          -- 'YYYY-MM', wg obowiązku podatkowego
    faktura_zakupu_id INTEGER NOT NULL UNIQUE REFERENCES faktura_zakupu (id),
    kod_kraju_tin TEXT,                           -- NULL dla usługodawcy spoza UE
    nr_kontrahenta TEXT NOT NULL,                 -- numer usługodawcy bez kodu kraju
    nazwa_kontrahenta TEXT NOT NULL,
    dowod_sprzedazy TEXT NOT NULL,                -- numer faktury usługodawcy
    data_wystawienia TEXT NOT NULL,
    data_sprzedazy TEXT,                          -- data zapłaty, gdy różni się od wystawienia
    -- Podstawa i podatek wprost wg K_xx ze schemy (SprzedazWiersz): K_27/K_28
    -- import usług z wyłączeniem usług od podatników VAT UE, K_29/K_30 import
    -- usług od podatników VAT UE (art. 28b). Wypełniona jest jedna para.
    k_27 TEXT,
    k_28 TEXT,
    k_29 TEXT,
    k_30 TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((k_27 IS NOT NULL AND k_28 IS NOT NULL AND k_29 IS NULL AND k_30 IS NULL)
        OR (k_29 IS NOT NULL AND k_30 IS NOT NULL AND k_27 IS NULL AND k_28 IS NULL))
);

CREATE INDEX idx_rejestr_vat_import_uslug_okres ON rejestr_vat_import_uslug (okres);

CREATE TRIGGER trg_rejestr_vat_import_uslug_entity_id
AFTER INSERT ON rejestr_vat_import_uslug
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_import_uslug
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
