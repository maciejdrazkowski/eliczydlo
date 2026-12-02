-- Migracja 0004: — faktury sprzedaży (FA(3)), numeracja ciągła,
-- wysyłka do KSeF, UPO.
--
-- Numeracja (numeracja FV/{rok}/{nn} bez dziur;
-- numer nie może się zmarnować ani
-- powtórzyć): `nr_w_roku` jest przydzielany i ZAPISYWANY w JEDNEJ
-- transakcji razem z wierszem `faktura_sprzedazy` (status='robocza') —
-- patrz `faktury/numeracja.py`. Przerwanie PRZED commitem nie zużywa
-- numeru (SQLite nic nie trwale zapisał, kolejna próba liczy ten sam
-- następny numer). Przerwanie PO commicie zostawia trwały wiersz
-- 'robocza' z już przypisanym numerem — do WZNOWIENIA, nigdy do
-- pominięcia (faktury/numeracja.py odmawia założyć nowy szkic, dopóki
-- istnieje niedokończony). UNIQUE(rok, nr_w_roku) jest ostatnią linią
-- obrony przeciw duplikatowi, nie jedynym mechanizmem.

CREATE TABLE IF NOT EXISTS faktura_sprzedazy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL UNIQUE,          -- 'FV/{rok}/{nr_w_roku}'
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
    waluta TEXT NOT NULL DEFAULT 'PLN',
    -- robocza: numer przydzielony, treść może być jeszcze niepełna/niewysłana.
    -- wyslana: sesja KSeF otwarta i faktura wysłana, czeka na przetworzenie.
    -- przyjeta: KSeF nadał nr_ksef, UPO pobrane.
    -- odrzucona: KSeF odrzucił fakturę (błąd merytoryczny/schema) — numer NIE wraca do puli.
    -- offline: wystawiona w trybie offline24, czeka na dosłanie do KSeF.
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
    UNIQUE (rok, nr_w_roku)
);

CREATE INDEX IF NOT EXISTS idx_faktura_sprzedazy_status ON faktura_sprzedazy (status);

CREATE TABLE IF NOT EXISTS pozycja_faktury_sprzedazy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    lp INTEGER NOT NULL,
    nazwa TEXT NOT NULL,
    ilosc TEXT NOT NULL,
    jm TEXT NOT NULL,
    cena_netto TEXT NOT NULL,
    wartosc_netto TEXT NOT NULL,
    stawka_vat TEXT NOT NULL,            -- '23'/'8'/'5'/'0'/'zw'/'np'
    kwota_vat TEXT NOT NULL,
    wartosc_brutto TEXT NOT NULL,
    UNIQUE (faktura_id, lp)
);
