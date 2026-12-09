-- Migracja 0067 — faktury zaliczkowe sprzedaży (FA(3) RodzajFaktury=ZAL).
--
-- POWÓD. Otrzymanie zapłaty przed wykonaniem usługi albo dostawy rodzi
-- obowiązek wystawienia faktury zaliczkowej (art. 106b ust. 1 pkt 4
-- ustawy o VAT) i obowiązek podatkowy w chwili otrzymania (art. 19a
-- ust. 8). Faktura zaliczkowa numeruje się w OSOBNEJ serii `ZAL/{rok}/{nr}`
-- (art. 106e ust. 1 pkt 2: kolejny numer w jednej lub więcej serii), więc
-- jej numery nie mieszają się z serią FV ani z korektami FK.
--
-- Seria `ROZ/{rok}/{nr}` (faktura rozliczeniowa po wykonaniu, art. 106f
-- ust. 3–4) jest dopuszczona w tym samym ograniczeniu już teraz: osobna
-- przebudowa tabeli dla kolejnej serii byłaby ryzykiem bez potrzeby.
--
-- PRZEBUDOWA, BO ZMIENIA SIĘ OGRANICZENIE TABELI. `CHECK (seria IN
-- ('FV','FK'))` z migracji 0041 nie przepuści ZAL ani ROZ, a SQLite nie
-- zmienia CHECK przez ALTER. Procedura jak w 0041: nowa tabela,
-- `INSERT … SELECT`, `DROP`, `RENAME`, straż kluczy obcych przed COMMIT.
-- Powód `PRAGMA foreign_keys = OFF`: na `faktura_sprzedazy (id)` wskazują
-- cztery tabele dzieci (patrz migracja 0041).
--
-- Definicja z 0041 plus kolumny z 0052 (`offline_przypadek`), 0053
-- (`offline_przypadek_zakonczono`) i 0065 (sprzedaż zagraniczna:
-- `netto_pln_kpir`, kursy NBP, `nabywca_kod_kraju`, `nabywca_rodzaj_id`),
-- odczytana z kolejności migracji.
-- Indeksy (`status`, `zastepuje_fakture_id`, `koryguje_fakture_id`) i
-- wyzwalacz `trg_faktura_sprzedazy_entity_id` są odtworzone dosłownie.
--
-- PARA CHECK:
--   * FV, ZAL i ROZ nie mają wskazania na korygowaną fakturę ani typu korekty;
--   * FK ma oba.
-- Faktura zaliczkowa nie koryguje żadnej faktury, więc jej wiersz ma NULL w obu.

-- (A) Straż wejścia: każdy istniejący numer ma znany prefiks serii.
CREATE TABLE _migracja_0067_straz (
    numer TEXT NOT NULL CHECK (numer LIKE 'FV/%' OR numer LIKE 'FK/%')
);
INSERT INTO _migracja_0067_straz (numer) SELECT numer FROM faktura_sprzedazy;
DROP TABLE _migracja_0067_straz;

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE faktura_sprzedazy_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL UNIQUE,          -- 'FV/{rok}/{nr}', 'FK/…', 'ZAL/…' albo 'ROZ/…'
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
    -- Netto wchodzące do KPiR (art. 14 ust. 3 pkt 1 ustawy o PIT). Dla ROZ to pełne
    -- netto zamówienia, a `netto` to tylko część po odjęciu zaliczek (art. 106f ust. 3).
    -- Dla pozostałych faktur równe `netto`. Zaliczka nie trafia do KPiR, więc jej
    -- wartość jest informacyjna.
    netto_przychodu TEXT,
    waluta TEXT NOT NULL DEFAULT 'PLN',
    -- Statusy: patrz migracja 0041. Dla faktury zaliczkowej `netto`, `vat`
    -- i `brutto` są kwotami ZALICZKI (netto = ZB − KP, vat = KP, brutto = ZB),
    -- a pozycje są opisem zamówienia (art. 106f ust. 1 pkt 4).
    status TEXT NOT NULL DEFAULT 'robocza'
        CHECK (status IN ('robocza', 'wyslana', 'przyjeta', 'odrzucona', 'offline')),
    tryb_wystawienia TEXT NOT NULL DEFAULT 'online' CHECK (tryb_wystawienia IN ('online', 'offline')),
    nr_ksef TEXT,
    ksef_session_ref TEXT,
    upo_ref TEXT,
    sciezka_xml TEXT,
    sciezka_upo TEXT,
    sciezka_pdf TEXT,
    weryfikacja_bialej_listy TEXT,       -- JSON zrzutu wyniku sprawdzenia (informacyjne, nie blokujące)
    potwierdzono_9a INTEGER NOT NULL DEFAULT 0 CHECK (potwierdzono_9a IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zaktualizowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    -- migracja 0016 — znacznik podmiotu.
    entity_id TEXT NOT NULL DEFAULT '',
    -- migracja 0017.
    usluga_budowlana INTEGER NOT NULL DEFAULT 0
        CHECK (usluga_budowlana IN (0, 1)),
    -- migracja 0020.
    powod_odrzucenia TEXT,
    zastepuje_fakture_id INTEGER
        REFERENCES faktura_sprzedazy (id),
    -- migracja 0027.
    rachunek_bankowy_iban TEXT
        CHECK (rachunek_bankowy_iban IS NULL OR trim(rachunek_bankowy_iban) <> ''),
    rachunek_bankowy_bank TEXT,
    -- migracja 0041 — faktura korygująca; 0067 — seria ZAL i ROZ.
    seria TEXT NOT NULL DEFAULT 'FV' CHECK (seria IN ('FV', 'FK', 'ZAL', 'ROZ')),
    koryguje_fakture_id INTEGER
        REFERENCES faktura_sprzedazy (id),
    typ_korekty INTEGER CHECK (typ_korekty IS NULL OR typ_korekty IN (1, 2, 3)),
    -- migracja 0052.
    offline_przypadek TEXT,
    -- migracja 0053.
    offline_przypadek_zakonczono TEXT,
    -- migracja 0065 — sprzedaż w walucie obcej i nabywca zagraniczny.
    -- NULL w `kurs_nbp` znaczy fakturę w PLN; `netto_pln_kpir` to podstawa
    -- KPiR po kursie z art. 11a ustawy o PIT (dla PLN równe `netto`).
    netto_pln_kpir TEXT,
    kurs_nbp TEXT,
    tabela_nbp TEXT,
    data_publikacji_kursu TEXT,
    kurs_pit_nbp TEXT,
    tabela_pit_nbp TEXT,
    data_publikacji_pit_kursu TEXT,
    nabywca_kod_kraju TEXT NOT NULL DEFAULT 'PL',
    nabywca_rodzaj_id TEXT NOT NULL DEFAULT 'nip'
        CHECK (nabywca_rodzaj_id IN ('nip', 'vat_ue', 'nr_id')),
    CHECK (
        (seria IN ('FV', 'ZAL', 'ROZ') AND koryguje_fakture_id IS NULL AND typ_korekty IS NULL)
        OR (seria = 'FK' AND koryguje_fakture_id IS NOT NULL AND typ_korekty IS NOT NULL)
    ),
    UNIQUE (seria, rok, nr_w_roku)
);

INSERT INTO faktura_sprzedazy_nowa (
    id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, netto_przychodu, waluta,
    status, tryb_wystawienia, nr_ksef, ksef_session_ref, upo_ref, sciezka_xml,
    sciezka_upo, sciezka_pdf, weryfikacja_bialej_listy, potwierdzono_9a,
    utworzono_ts, zaktualizowano_ts, entity_id, usluga_budowlana, powod_odrzucenia,
    zastepuje_fakture_id, rachunek_bankowy_iban, rachunek_bankowy_bank,
    seria, koryguje_fakture_id, typ_korekty, offline_przypadek, offline_przypadek_zakonczono,
    netto_pln_kpir, kurs_nbp, tabela_nbp, data_publikacji_kursu, kurs_pit_nbp,
    tabela_pit_nbp, data_publikacji_pit_kursu, nabywca_kod_kraju, nabywca_rodzaj_id
)
SELECT
    id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, netto, waluta,
    status, tryb_wystawienia, nr_ksef, ksef_session_ref, upo_ref, sciezka_xml,
    sciezka_upo, sciezka_pdf, weryfikacja_bialej_listy, potwierdzono_9a,
    utworzono_ts, zaktualizowano_ts, entity_id, usluga_budowlana, powod_odrzucenia,
    zastepuje_fakture_id, rachunek_bankowy_iban, rachunek_bankowy_bank,
    seria, koryguje_fakture_id, typ_korekty, offline_przypadek, offline_przypadek_zakonczono,
    netto_pln_kpir, kurs_nbp, tabela_nbp, data_publikacji_kursu, kurs_pit_nbp,
    tabela_pit_nbp, data_publikacji_pit_kursu, nabywca_kod_kraju, nabywca_rodzaj_id
FROM faktura_sprzedazy;

DROP TABLE faktura_sprzedazy;
ALTER TABLE faktura_sprzedazy_nowa RENAME TO faktura_sprzedazy;

-- `DROP TABLE` zabiera indeksy i wyzwalacze razem z tabelą — tekst
-- odtworzony z migracji 0004, 0016, 0020 i 0041.
CREATE INDEX idx_faktura_sprzedazy_status ON faktura_sprzedazy (status);

CREATE INDEX idx_faktura_sprzedazy_zastepuje
    ON faktura_sprzedazy (zastepuje_fakture_id);

CREATE INDEX idx_faktura_sprzedazy_koryguje
    ON faktura_sprzedazy (koryguje_fakture_id);

-- Faktura rozliczeniowa ROZ (art. 106f ust. 3) wskazuje zaliczki ZAL, które rozlicza.
-- Ten sam wiersz nie może wystąpić dwa razy w jednym rozliczeniu, a zaliczkę
-- rozlicza co najwyżej jedna faktura nieodrzucona (`faktury.wystaw` sprawdza to
-- przed rezerwacją numeru). Straż wyjścia poniżej pilnuje obu kluczy.
CREATE TABLE rozliczenie_zaliczki (
    rozliczenie_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    zaliczka_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    entity_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (rozliczenie_id, zaliczka_id)
);

CREATE INDEX idx_rozliczenie_zaliczki_zaliczka
    ON rozliczenie_zaliczki (zaliczka_id);

CREATE TRIGGER trg_rozliczenie_zaliczki_entity_id
AFTER INSERT ON rozliczenie_zaliczki
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rozliczenie_zaliczki
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_faktura_sprzedazy_entity_id
AFTER INSERT ON faktura_sprzedazy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_sprzedazy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- (B) Straż wyjścia: po przebudowie żadne wskazanie na
-- `faktura_sprzedazy (id)` nie może być złamane. Filtr po rodzicu jest
-- celowy (jak w 0047): `pragma_foreign_key_check` bez filtra liczy sieroty
-- w CAŁEJ bazie, a osierocony wiersz w niezwiązanej tabeli nie jest sprawą
-- tej przebudowy i nie może blokować migracji.
CREATE TABLE _migracja_0067_straz_wyjscia (
    zlamane INTEGER NOT NULL CHECK (zlamane = 0)
);
INSERT INTO _migracja_0067_straz_wyjscia (zlamane)
    SELECT count(*) FROM pragma_foreign_key_check WHERE "parent" = 'faktura_sprzedazy';
DROP TABLE _migracja_0067_straz_wyjscia;

COMMIT;

PRAGMA foreign_keys = ON;
