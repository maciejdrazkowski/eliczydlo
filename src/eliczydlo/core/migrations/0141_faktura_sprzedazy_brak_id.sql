-- Migracja 0141: nabywca krajowy bez NIP (`BrakID` w FA(3)) jako rodzaj identyfikatora
-- faktury sprzedaży oraz oznaczenie faktury do paragonu (FP). Kolumna `nabywca_rodzaj_id`
-- z migracji 0065 i 0067 dopuszczała 'nip', 'vat_ue' i 'nr_id'; SQLite nie zmienia CHECK bez
-- przebudowy tabeli, więc przebudowa idzie wzorem migracji 0067: nowa tabela, przepisanie
-- wierszy, podmiana nazwy. Flaga `faktura_do_paragonu` trafia do rejestru VAT jako TypDokumentu FP.
--
-- Powód `PRAGMA foreign_keys = OFF`: na `faktura_sprzedazy (id)` wskazują tabele dzieci
-- (pozycja, rejestr sprzedaży, wyciąg, próby wysyłki KSeF, dekrety, różnice kursowe,
-- rozliczenia zaliczek). Po przebudowie straż na końcu sprawdza, że żaden klucz obcy
-- nie został złamany.
--
-- Definicja z migracji 0067 i kolejnych (kolumny i CHECK z bazy zmigrowanej do 0187).

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE faktura_sprzedazy_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL UNIQUE,
    rok INTEGER NOT NULL,
    nr_w_roku INTEGER NOT NULL,
    data_wystawienia TEXT,
    data_sprzedazy TEXT,
    sprzedawca_nip TEXT,
    nabywca_nip TEXT,
    nabywca_nazwa TEXT,
    nabywca_adres TEXT,
    tryb_vat TEXT CHECK (tryb_vat IN ('vat', 'zwolniony_113')),
    netto TEXT,
    vat TEXT,
    brutto TEXT,
    netto_przychodu TEXT,
    waluta TEXT NOT NULL DEFAULT 'PLN',
    status TEXT NOT NULL DEFAULT 'robocza'
        CHECK (status IN ('robocza', 'wyslana', 'przyjeta', 'odrzucona', 'offline')),
    tryb_wystawienia TEXT NOT NULL DEFAULT 'online' CHECK (tryb_wystawienia IN ('online', 'offline')),
    nr_ksef TEXT,
    ksef_session_ref TEXT,
    upo_ref TEXT,
    sciezka_xml TEXT,
    sciezka_upo TEXT,
    sciezka_pdf TEXT,
    weryfikacja_bialej_listy TEXT,
    potwierdzono_9a INTEGER NOT NULL DEFAULT 0 CHECK (potwierdzono_9a IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zaktualizowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    usluga_budowlana INTEGER NOT NULL DEFAULT 0
        CHECK (usluga_budowlana IN (0, 1)),
    powod_odrzucenia TEXT,
    zastepuje_fakture_id INTEGER
        REFERENCES faktura_sprzedazy (id),
    rachunek_bankowy_iban TEXT
        CHECK (rachunek_bankowy_iban IS NULL OR trim(rachunek_bankowy_iban) <> ''),
    rachunek_bankowy_bank TEXT,
    seria TEXT NOT NULL DEFAULT 'FV' CHECK (seria IN ('FV', 'FK', 'ZAL', 'ROZ')),
    koryguje_fakture_id INTEGER
        REFERENCES faktura_sprzedazy (id),
    typ_korekty INTEGER CHECK (typ_korekty IS NULL OR typ_korekty IN (1, 2, 3)),
    offline_przypadek TEXT,
    offline_przypadek_zakonczono TEXT,
    netto_pln_kpir TEXT,
    kurs_nbp TEXT,
    tabela_nbp TEXT,
    data_publikacji_kursu TEXT,
    kurs_pit_nbp TEXT,
    tabela_pit_nbp TEXT,
    data_publikacji_pit_kursu TEXT,
    nabywca_kod_kraju TEXT NOT NULL DEFAULT 'PL',
    nabywca_rodzaj_id TEXT NOT NULL DEFAULT 'nip'
        CHECK (nabywca_rodzaj_id IN ('nip', 'vat_ue', 'nr_id', 'brak_id')),
    vat_ue_posrednik INTEGER NOT NULL DEFAULT 0
        CHECK (vat_ue_posrednik IN (0, 1)),
    faktura_do_paragonu INTEGER NOT NULL DEFAULT 0
        CHECK (faktura_do_paragonu IN (0, 1)),
    CHECK (
        (seria IN ('FV', 'ZAL', 'ROZ') AND koryguje_fakture_id IS NULL AND typ_korekty IS NULL)
        OR (seria = 'FK' AND koryguje_fakture_id IS NOT NULL AND typ_korekty IS NOT NULL)
    ),
    UNIQUE (seria, rok, nr_w_roku)
);

INSERT INTO faktura_sprzedazy_nowa (
    id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, netto_przychodu,
    waluta, status, tryb_wystawienia, nr_ksef, ksef_session_ref, upo_ref, sciezka_xml,
    sciezka_upo, sciezka_pdf, weryfikacja_bialej_listy, potwierdzono_9a, utworzono_ts,
    zaktualizowano_ts, entity_id, usluga_budowlana, powod_odrzucenia, zastepuje_fakture_id,
    rachunek_bankowy_iban, rachunek_bankowy_bank, seria, koryguje_fakture_id, typ_korekty,
    offline_przypadek, offline_przypadek_zakonczono, netto_pln_kpir, kurs_nbp, tabela_nbp,
    data_publikacji_kursu, kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu,
    nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik, faktura_do_paragonu
)
SELECT
    id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, netto_przychodu,
    waluta, status, tryb_wystawienia, nr_ksef, ksef_session_ref, upo_ref, sciezka_xml,
    sciezka_upo, sciezka_pdf, weryfikacja_bialej_listy, potwierdzono_9a, utworzono_ts,
    zaktualizowano_ts, entity_id, usluga_budowlana, powod_odrzucenia, zastepuje_fakture_id,
    rachunek_bankowy_iban, rachunek_bankowy_bank, seria, koryguje_fakture_id, typ_korekty,
    offline_przypadek, offline_przypadek_zakonczono, netto_pln_kpir, kurs_nbp, tabela_nbp,
    data_publikacji_kursu, kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu,
    nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik, 0
FROM faktura_sprzedazy;

DROP TABLE faktura_sprzedazy;
ALTER TABLE faktura_sprzedazy_nowa RENAME TO faktura_sprzedazy;

-- `DROP TABLE` zabiera indeksy i wyzwalacze razem z tabelą.
CREATE INDEX idx_faktura_sprzedazy_status ON faktura_sprzedazy (status);

CREATE INDEX idx_faktura_sprzedazy_zastepuje
    ON faktura_sprzedazy (zastepuje_fakture_id);

CREATE INDEX idx_faktura_sprzedazy_koryguje
    ON faktura_sprzedazy (koryguje_fakture_id);

CREATE TRIGGER trg_faktura_sprzedazy_entity_id
AFTER INSERT ON faktura_sprzedazy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_sprzedazy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Straż wyjścia: żaden klucz obcy wskazujący na `faktura_sprzedazy` nie może być złamany.
-- Filtr po rodzicu, jak w 0047 i 0067: osierocony wiersz w niezwiązanej tabeli nie jest
-- sprawą tej przebudowy.
CREATE TABLE _migracja_0141_straz_wyjscia (
    zlamane INTEGER NOT NULL CHECK (zlamane = 0)
);
INSERT INTO _migracja_0141_straz_wyjscia (zlamane)
    SELECT count(*) FROM pragma_foreign_key_check WHERE "parent" = 'faktura_sprzedazy';
DROP TABLE _migracja_0141_straz_wyjscia;

COMMIT;

PRAGMA foreign_keys = ON;
