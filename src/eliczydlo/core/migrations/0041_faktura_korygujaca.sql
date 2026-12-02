-- Migracja 0041 — faktura korygująca sprzedaży FA(3) (RodzajFaktury=KOR).
--
-- POWÓD. FV/2026/2 ma błędną cenę i trzeba ją skorygować
-- fakturą korygującą w KSeF. Reguła: korekty mają OSOBNĄ
-- serię `FK/{rok}/{nr}`, ciągłą w roku (pierwsza FK/2026/1), a nie
-- kolejne numery serii FV.
--
-- KOREKTA JEST WIERSZEM `faktura_sprzedazy`, NIE OSOBNĄ TABELĄ. Korekta
-- jest fakturą sprzedaży w każdym znaczeniu, które program już obsługuje:
-- idzie do KSeF (próba wysyłki `proba_wysylki_ksef.faktura_id`), ma
-- wiersz w rejestrze VAT (`rejestr_vat_sprzedaz.faktura_sprzedazy_id`,
-- NOT NULL UNIQUE), wpis w KPiR (`kpir_wpis.zrodlo_typ =
-- 'faktura_sprzedazy'`, wartość z CHECK-a) i dokument w rejestrze
-- dokumentów (`dokument.rodzaj = 'faktura_sprzedazy'`). Osobna tabela
-- korekt wymagałaby przebudowy CZTERECH tabel (trzy CHECK-i i jeden
-- NOT NULL UNIQUE) i drugiej, równoległej ścieżki wysyłki do KSeF.
--
-- PRZEBUDOWA, BO ZMIENIA SIĘ OGRANICZENIE TABELI. Seria FK numeruje się
-- od 1 w roku, więc FK/2026/1 ma (rok, nr_w_roku) = (2026, 1) — dokładnie
-- to samo co FV/2026/1. `UNIQUE (rok, nr_w_roku)` z migracji 0004 by ją
-- odrzucił, a SQLite nie zmienia ograniczenia tabeli przez ALTER. Nowe
-- ograniczenie to `UNIQUE (seria, rok, nr_w_roku)`: dla serii FV znaczy
-- dokładnie to samo co stare (wszystkie istniejące wiersze dostają
-- `seria = 'FV'`), a seria FK ma własną, niezależną przestrzeń numerów.
--
-- DLACZEGO `PRAGMA foreign_keys = OFF`, choć migracje 0026, 0035 i 0039
-- radzą go unikać. Tamte przebudowy dotyczyły tabel BEZ dzieci (albo z
-- samowskazaniem, które dało się rozpiąć). Na `faktura_sprzedazy (id)`
-- wskazują CZTERY tabele: `pozycja_faktury_sprzedazy`,
-- `rejestr_vat_sprzedaz`, `proba_wysylki_ksef`, `wyciag_pozycja` — plus
-- samowskazanie `zastepuje_fakture_id`. Przy włączonych więzach
-- `DROP TABLE faktura_sprzedazy` wykonuje niejawne `DELETE`, które te
-- wskazania łamie, a `ALTER TABLE ... RENAME` starej tabeli przepisałby
-- wskazania dzieci na nazwę tabeli, która zaraz zniknie. Zostaje więc
-- procedura migracji 0009 (ta sama sytuacja: `faktura_zakupu` z dwojgiem
-- dzieci): nowa tabela, `INSERT … SELECT`, `DROP`, `RENAME`. Identyfikatory
-- się nie zmieniają, więc wskazania dzieci są po podmianie nazwy poprawne.
-- Ryzyko „więzy zostają wyłączone, gdy coś padnie" jest ograniczone tak:
--   * całość biegnie w JEDNEJ transakcji (`BEGIN` … `COMMIT`) — błąd w
--     środku nie zostawia półprzebudowanej tabeli (połączenie zamknięte
--     bez COMMIT wycofuje wszystko, a `db.migruj` nie zapisze wersji);
--   * przed COMMIT straż (B) odmawia, jeśli `pragma_foreign_key_check`
--     znajdzie choćby jedno złamane wskazanie.
--
-- Definicja niżej pochodzi z `sqlite_master` bazy zmigrowanej do 0040
-- włącznie, ODCZYTANEJ NA ŻYWO (nie z migracji 0004 — kolumny z 0016,
-- 0017, 0020 i 0027 są dopisane ALTER-em). Przebudowa nie kopiuje niczego,
-- czego się jawnie nie wypisze: oba indeksy (`idx_faktura_sprzedazy_status`,
-- `idx_faktura_sprzedazy_zastepuje`) i wyzwalacz
-- `trg_faktura_sprzedazy_entity_id` są odtworzone niżej dosłownie.
--
-- NOWE KOLUMNY:
--   * `seria` — 'FV' (faktura podstawowa) albo 'FK' (korygująca);
--   * `koryguje_fakture_id` — faktura korygowana (tylko FK);
--   * `typ_korekty` — `Fa/TypKorekty` FA(3): 1 = skutek w dacie ujęcia
--     faktury pierwotnej, 2 = w dacie wystawienia korekty, 3 = w dacie
--     innej. Ten sam znacznik jest w XML (źródło prawdy); kolumna jest po
--     to, żeby rejestr VAT wyznaczył okres bez parsowania pliku.
-- CHECK spina je w pary: faktura FV nie ma ani wskazania, ani typu, a
-- FK ma oba — także jako szkic `robocza`, bo numer FK rezerwuje się dla
-- konkretnej korekty (`faktury.numeracja.zarezerwuj_numer`).
--
-- `pozycja_faktury_sprzedazy.stan_przed` (ALTER, bez przebudowy) to
-- `FaWiersz/StanPrzed` FA(3): wiersz „przed korektą" w korekcie metodą
-- „przed i po" (broszura MF FA(3); uzasadnienie w `faktury/fa3.py`).
-- Pozycje faktury korygującej odpowiadają wierszom XML 1:1, a rejestr VAT
-- liczy różnicę „po minus przed" z nich samych — tak jak P_13_x w XML.

-- (A) Straż wejścia: tabela pomocnicza z CHECK-iem, który odmówi, gdyby
-- w bazie istniał numer niezgodny z jedyną dotąd serią. Taki wiersz
-- dostałby `seria = 'FV'` mimo innego numeru i nikt by tego nie zauważył.
CREATE TABLE _migracja_0041_straz (
    numer TEXT NOT NULL CHECK (numer LIKE 'FV/%')
);
INSERT INTO _migracja_0041_straz (numer) SELECT numer FROM faktura_sprzedazy;
DROP TABLE _migracja_0041_straz;

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE faktura_sprzedazy_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL UNIQUE,          -- 'FV/{rok}/{nr_w_roku}' albo 'FK/{rok}/{nr_w_roku}'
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
    -- migracja 0041 — faktura korygująca.
    seria TEXT NOT NULL DEFAULT 'FV' CHECK (seria IN ('FV', 'FK')),
    koryguje_fakture_id INTEGER
        REFERENCES faktura_sprzedazy (id),
    typ_korekty INTEGER CHECK (typ_korekty IS NULL OR typ_korekty IN (1, 2, 3)),
    CHECK (
        (seria = 'FV' AND koryguje_fakture_id IS NULL AND typ_korekty IS NULL)
        OR (seria = 'FK' AND koryguje_fakture_id IS NOT NULL AND typ_korekty IS NOT NULL)
    ),
    UNIQUE (seria, rok, nr_w_roku)
);

INSERT INTO faktura_sprzedazy_nowa (
    id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, waluta,
    status, tryb_wystawienia, nr_ksef, ksef_session_ref, upo_ref, sciezka_xml,
    sciezka_upo, sciezka_pdf, weryfikacja_bialej_listy, potwierdzono_9a,
    utworzono_ts, zaktualizowano_ts, entity_id, usluga_budowlana, powod_odrzucenia,
    zastepuje_fakture_id, rachunek_bankowy_iban, rachunek_bankowy_bank,
    seria, koryguje_fakture_id, typ_korekty
)
SELECT
    id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip,
    nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, waluta,
    status, tryb_wystawienia, nr_ksef, ksef_session_ref, upo_ref, sciezka_xml,
    sciezka_upo, sciezka_pdf, weryfikacja_bialej_listy, potwierdzono_9a,
    utworzono_ts, zaktualizowano_ts, entity_id, usluga_budowlana, powod_odrzucenia,
    zastepuje_fakture_id, rachunek_bankowy_iban, rachunek_bankowy_bank,
    'FV', NULL, NULL
FROM faktura_sprzedazy;

DROP TABLE faktura_sprzedazy;
ALTER TABLE faktura_sprzedazy_nowa RENAME TO faktura_sprzedazy;

-- `DROP TABLE` zabiera indeksy i wyzwalacze razem z tabelą — tekst
-- dosłownie ze `sqlite_master` sprzed przebudowy.
CREATE INDEX idx_faktura_sprzedazy_status ON faktura_sprzedazy (status);

CREATE INDEX idx_faktura_sprzedazy_zastepuje
    ON faktura_sprzedazy (zastepuje_fakture_id);

CREATE TRIGGER trg_faktura_sprzedazy_entity_id
AFTER INSERT ON faktura_sprzedazy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_sprzedazy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE INDEX idx_faktura_sprzedazy_koryguje
    ON faktura_sprzedazy (koryguje_fakture_id);

ALTER TABLE pozycja_faktury_sprzedazy
    ADD COLUMN stan_przed INTEGER NOT NULL DEFAULT 0 CHECK (stan_przed IN (0, 1));

-- (B) Straż wyjścia: żadne wskazanie na `faktura_sprzedazy (id)` (ani
-- żadne inne) nie może być po przebudowie złamane. CHECK odmawia, a
-- transakcja nie dochodzi do COMMIT.
CREATE TABLE _migracja_0041_straz_wyjscia (
    zlamane INTEGER NOT NULL CHECK (zlamane = 0)
);
INSERT INTO _migracja_0041_straz_wyjscia (zlamane)
    SELECT count(*) FROM pragma_foreign_key_check;
DROP TABLE _migracja_0041_straz_wyjscia;

COMMIT;

PRAGMA foreign_keys = ON;
