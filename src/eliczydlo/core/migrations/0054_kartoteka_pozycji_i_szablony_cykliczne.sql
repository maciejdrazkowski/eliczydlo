-- Migracja 0054: kartoteka pozycji faktur (`pozycja_kartoteki`), szablony
-- faktur cyklicznych (`szablon_cykliczny`) i plany faktur do
-- zatwierdzenia (`plan_faktury`).
--
-- POWÓD. Pozycje faktur wpisywano do tej pory od zera przy każdym
-- wystawieniu, a faktury powtarzalne co miesiąc (najem, abonament, rata)
-- trzeba było składać ręcznie. Kartoteka pozycji trzyma definicję jednej
-- pozycji; szablon cykliczny trzyma nagłówek z pozycjami i rytm
-- wystawiania; `plan_faktury` trzyma PRZYGOTOWANY szkic faktury do
-- zatwierdzenia (`wystaw podobną` i termin cyklu).
--
-- Plany są wierszami bazy, nie plikami w `20_BIEZACE`: zrzut bazy
-- (`backup zrzut`) przenosi je razem ze znacznikiem stanu, a okno zdalne
-- czyta wyłącznie kopię bazy. `UNIQUE (szablon_id, termin)` jest brzegiem
-- cyklu — szablon nigdy nie dostanie dwóch planów na ten sam termin, a
-- `uruchom` liczy brakujące terminy z tej tabeli (bez kolumny
-- znacznika do rozjeżdżania się).
--
-- Plan NIE jest fakturą: nie ma numeru i nie ma wiersza w
-- `faktura_sprzedazy`. Numer i wiersz powstają dopiero przy
-- `wystaw-z-planu`, tą samą ścieżką co `faktury wystaw`; stany planu:
-- `czeka` -> `wystawiana` -> `wystawiona` (z numerem) albo `odrzucona`
-- (KSeF odmówił); `porzucona` to jawne odrzucenie przez właściciela
-- (`faktury plan odrzuc`), także rozstrzygnięcie `wystawiana` bez wyniku.
--
-- Kwoty w TEXT (jak `pozycja_faktury_sprzedazy`, migracja 0004) — SQLite
-- nie ma dziesiętnych, a liczenia na napisach robi warstwa domenowa.
-- `dzien_wystawienia` ograniczony do 1-28: dzień 29-31 nie istnieje w
-- każdym miesiącu, a przeskakiwanie go program zostawia człowiekowi,
-- nie zgaduje za niego.

CREATE TABLE pozycja_kartoteki (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL,
    jm TEXT NOT NULL,
    cena_netto TEXT NOT NULL,
    stawka_vat TEXT NOT NULL,
    zalacznik_15 INTEGER NOT NULL DEFAULT 0 CHECK (zalacznik_15 IN (0, 1)),
    aktywna INTEGER NOT NULL DEFAULT 1 CHECK (aktywna IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zaktualizowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_pozycja_kartoteki_aktywna
    ON pozycja_kartoteki (aktywna);

CREATE TABLE szablon_cykliczny (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL,
    nabywca_nip TEXT NOT NULL,
    nabywca_nazwa TEXT NOT NULL,
    nabywca_adres_l1 TEXT NOT NULL,
    nabywca_adres_l2 TEXT NOT NULL,
    tryb_vat TEXT NOT NULL CHECK (tryb_vat IN ('vat', 'zwolniony_113')),
    miejsce_wystawienia TEXT NOT NULL,
    -- Adres sprzedawcy na fakturze z tego szablonu (linie FA(3) P_1
    -- sprzedawcy); NIP i nazwa sprzedawcy NIE są tu trzymane, bo idą
    -- z configu podmiotu w chwili zatwierdzenia planu.
    sprzedawca_adres_l1 TEXT NOT NULL,
    sprzedawca_adres_l2 TEXT NOT NULL,
    -- NULL = faktura bez terminu płatności (element Platnosc nie powstaje).
    termin_platnosci_dni INTEGER,
    -- Lista wierszy w kształcie formularza faktury (JSON): nazwa, ilosc,
    -- jm, cena_netto, stawka_vat, zalacznik_15.
    pozycje TEXT NOT NULL,
    -- Oznaczenia księgowe dla rejestru VAT — jawne w szablonie, więc
    -- plan z tego szablonu nie traci GTU/TP po drodze do rejestru.
    gtu TEXT NOT NULL DEFAULT '',
    tp INTEGER NOT NULL DEFAULT 0 CHECK (tp IN (0, 1)),
    usluga_budowlana INTEGER NOT NULL DEFAULT 0 CHECK (usluga_budowlana IN (0, 1)),
    co_ile_miesiecy INTEGER NOT NULL CHECK (co_ile_miesiecy >= 1),
    dzien_wystawienia INTEGER NOT NULL CHECK (dzien_wystawienia BETWEEN 1 AND 28),
    -- RRRR-MM-DD pierwszego terminu wystawienia.
    od TEXT NOT NULL,
    aktywny INTEGER NOT NULL DEFAULT 1 CHECK (aktywny IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zaktualizowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE plan_faktury (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- 'cykliczna': plan terminu szablonu (szablon_id + termin wypełnione);
    -- 'podobna': plan z istniejącej faktury (numer_zrodlowy wypełniony).
    zrodlo TEXT NOT NULL CHECK (zrodlo IN ('cykliczna', 'podobna')),
    szablon_id INTEGER REFERENCES szablon_cykliczny(id),
    numer_zrodlowy TEXT,
    -- RRRR-MM-DD terminu cyklu; dla 'podobna' NULL. UNIQUE poniżej jest
    -- brzegiem cyklu: pary (szablon_id, NULL) się nie powtarzają, bo
    -- w SQLite NULL != NULL.
    termin TEXT,
    nabywca_nip TEXT NOT NULL,
    -- Nagłówek w kształcie `PolaFaktury` (`klienci.formularze_faktury`):
    -- data_wystawienia, data_sprzedazy, miejsce_wystawienia,
    -- sprzedawca_adres_l1, sprzedawca_adres_l2, nabywca_nazwa,
    -- nabywca_adres_l1, nabywca_adres_l2, tryb_vat, usluga_budowlana.
    pola TEXT NOT NULL,
    -- Wiersze pozycji w kształcie formularza (JSON).
    pozycje TEXT NOT NULL,
    -- Termin płatności jako LICZBA dni od daty wystawienia, która
    -- faktycznie idzie na fakturę; liczony przy zatwierdzeniu planu.
    -- NULL = faktura bez terminu.
    termin_platnosci_dni INTEGER,
    gtu TEXT NOT NULL DEFAULT '',
    tp INTEGER NOT NULL DEFAULT 0 CHECK (tp IN (0, 1)),
    usluga_budowlana INTEGER NOT NULL DEFAULT 0 CHECK (usluga_budowlana IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'czeka' CHECK (
        status IN ('czeka', 'wystawiana', 'wystawiona', 'odrzucona', 'porzucona')
    ),
    -- Id i numer faktury utworzonej przy zatwierdzeniu; NULL, dopóki
    -- plan nie został wystawiony.
    faktura_id INTEGER,
    numer TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zaktualizowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (szablon_id, termin)
);

CREATE INDEX IF NOT EXISTS idx_plan_faktury_status
    ON plan_faktury (status);

-- Znacznik podmiotu: wiersz dostaje `entity_id` z tabeli `podmiot` zaraz po
-- wstawieniu, tak jak w pozostałych tabelach biznesowych (wzór: migracja 0055).
CREATE TRIGGER trg_pozycja_kartoteki_entity_id
AFTER INSERT ON pozycja_kartoteki
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pozycja_kartoteki
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_szablon_cykliczny_entity_id
AFTER INSERT ON szablon_cykliczny
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE szablon_cykliczny
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_plan_faktury_entity_id
AFTER INSERT ON plan_faktury
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE plan_faktury
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
