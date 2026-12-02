-- Migracja 0005: rejestry VAT sprzedaży i zakupu z
-- kompletem pól wymaganych przez JPK_V7M(3) (SprzedazWiersz/ZakupWiersz,
-- `eliczydlo/core/schematy_xsd/JPK_V7M(3)_schemat.xsd`).
--
-- `rejestr_vat` jest CZYSTYM KONSUMENTEM: zasila się z
-- `faktura_sprzedazy`+`pozycja_faktury_sprzedazy` i
-- `faktura_zakupu`, nigdy nie pisze do `kpir_wpis`. Jeden wiersz
-- rejestru na jedną fakturę źródłową (UNIQUE na kluczu obcym) —
-- ponowne zasilenie tej samej faktury jest no-op (idempotencja pull-a
-- analogicznie do `ksef_stan_pobierania`), nie duplikatem.
--
-- GTU_01..13 i oznaczenia procedur/dowodów NIE są wyliczane automatycznie
-- z treści faktury (nazwa/PKWiU) — to klasyfikacja podatnika (dokładnie
-- jak `zalacznik_15`), program tylko ją zapamiętuje i
-- domyślnie zakłada "nie dotyczy" (roboty budowlane zwykle nie mają
-- żadnego GTU — GTU_10 dotyczy DOSTAWY budynków/budowli/gruntów, nie
-- USŁUGI budowlanej, patrz `eliczydlo/rejestr_vat/README.md`).
--
-- Oznaczenie MPP: ZNIESIONE w ewidencji JPK_V7M (rozporządzenie MF z
-- 29.06.2021, Dz.U. 2021 poz. 1179, obowiązuje od 01.07.2021) —
-- `JPK_V7M(3)_schemat.xsd` faktycznie NIE zawiera elementu MPP w
-- `SprzedazWiersz`/`ZakupWiersz` (zweryfikowane wprost w schemie, nie w
-- pamięci). Adnotacja "mechanizm podzielonej płatności" NA FAKTURZE
-- i oznaczenie MPP W EWIDENCJI JPK to dwie
-- różne, świadomie niepołączone rzeczy — tabela poniżej celowo NIE ma
-- kolumny "mpp".

CREATE TABLE IF NOT EXISTS rejestr_vat_sprzedaz (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                         -- 'YYYY-MM', wg daty sprzedaży (obowiązek podatkowy)
    faktura_sprzedazy_id INTEGER NOT NULL UNIQUE REFERENCES faktura_sprzedazy (id),
    nr_kontrahenta TEXT NOT NULL,                 -- NIP nabywcy (PL, sprzedaż wyłącznie krajowa B2B/B2G)
    nazwa_kontrahenta TEXT NOT NULL,
    dowod_sprzedazy TEXT NOT NULL,                -- numer faktury (FV/{rok}/{nn})
    data_wystawienia TEXT NOT NULL,
    data_sprzedazy TEXT,
    nr_ksef TEXT,                                 -- NULL gdy faktura offline i jeszcze niedosłana (element "OFF")
    off INTEGER NOT NULL DEFAULT 0 CHECK (off IN (0, 1)),
    -- Oznaczenie dowodu sprzedaży (TDowoduSprzedazy w schemie): RO/WEW/FP.
    -- Program nie wystawia paragonów (brak kasy fiskalnej)
    -- RO/FP więc w praktyce nie wystąpią, ale pole zostaje
    -- ustawialne na wypadek dowodu wewnętrznego (WEW).
    typ_dokumentu TEXT CHECK (typ_dokumentu IN ('RO', 'WEW', 'FP') OR typ_dokumentu IS NULL),
    gtu_01 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_01 IN (0, 1)),
    gtu_02 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_02 IN (0, 1)),
    gtu_03 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_03 IN (0, 1)),
    gtu_04 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_04 IN (0, 1)),
    gtu_05 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_05 IN (0, 1)),
    gtu_06 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_06 IN (0, 1)),
    gtu_07 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_07 IN (0, 1)),
    gtu_08 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_08 IN (0, 1)),
    gtu_09 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_09 IN (0, 1)),
    gtu_10 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_10 IN (0, 1)), -- dostawa budynków/budowli/gruntów — NIE usługa budowlana
    gtu_11 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_11 IN (0, 1)),
    gtu_12 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_12 IN (0, 1)),
    gtu_13 INTEGER NOT NULL DEFAULT 0 CHECK (gtu_13 IN (0, 1)),
    tp INTEGER NOT NULL DEFAULT 0 CHECK (tp IN (0, 1)),  -- powiązania art. 32 ust. 2 pkt 1 ustawy o VAT
    -- Podstawy/podatek per stawka — nazwy kolumn wprost wg K_xx ze schemy
    -- (SprzedazWiersz): K_10 zwolniona, K_13 stawka 0% krajowa, K_15/K_16
    -- stawka 5%, K_17/K_18 stawka 7/8%, K_19/K_20 stawka 22/23%. Kwoty
    -- jako TEXT (Decimal), zero float w modułach domenowych.
    k_10 TEXT,
    k_13 TEXT,
    k_15 TEXT,
    k_16 TEXT,
    k_17 TEXT,
    k_18 TEXT,
    k_19 TEXT,
    k_20 TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_rejestr_vat_sprzedaz_okres ON rejestr_vat_sprzedaz (okres);

CREATE TABLE IF NOT EXISTS rejestr_vat_zakup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                          -- 'YYYY-MM', wg daty otrzymania/zakupu (prawo do odliczenia)
    faktura_zakupu_id INTEGER NOT NULL UNIQUE REFERENCES faktura_zakupu (id),
    nr_dostawcy TEXT,
    nazwa_dostawcy TEXT NOT NULL,
    dowod_zakupu TEXT NOT NULL,                   -- numer faktury dostawcy
    data_zakupu TEXT NOT NULL,
    data_wplywu TEXT,
    nr_ksef TEXT,
    off INTEGER NOT NULL DEFAULT 0 CHECK (off IN (0, 1)),
    -- Oznaczenie dowodu nabycia (TDowoduZakupu w schemie): MK/VAT_RR/WEW.
    dokument_zakupu TEXT CHECK (dokument_zakupu IN ('MK', 'VAT_RR', 'WEW') OR dokument_zakupu IS NULL),
    imp INTEGER NOT NULL DEFAULT 0 CHECK (imp IN (0, 1)),  -- import towarów rozliczany w deklaracji (art. 33a)
    -- Decyzja księgowa (jak `kolumna_kosztu` w kpir.model): prawo do
    -- odliczenia pełne / częściowe (prewspółczynnik/współczynnik,
    -- `proporcja_odliczenia` w [0,1]) / brak. Faktury 'brak' NIE wchodzą
    -- do ewidencji JPK (jpk.v7m) — brak podstawy do wykazania jakiejkolwiek
    -- kwoty K_40-K_43 — ale zostają w tym rejestrze dla audytu/uzgodnienia.
    prawo_do_odliczenia TEXT NOT NULL DEFAULT 'pelne'
        CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    proporcja_odliczenia TEXT,                     -- Decimal 0..1, wypełniona TYLKO gdy 'czesciowe'
    srodek_trwaly INTEGER NOT NULL DEFAULT 0 CHECK (srodek_trwaly IN (0, 1)),  -- K_40/K_41 zamiast K_42/K_43
    -- Wartość netto i VAT naliczony PO zastosowaniu prawa do odliczenia —
    -- NULL gdy prawo_do_odliczenia='brak' (nic nie wchodzi do deklaracji).
    k_40 TEXT,
    k_41 TEXT,
    k_42 TEXT,
    k_43 TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_rejestr_vat_zakup_okres ON rejestr_vat_zakup (okres);
