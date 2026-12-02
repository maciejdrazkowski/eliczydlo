-- Migracja 0007: import wyciągów
-- bankowych (MT940/CSV) i dopasowanie płatności do faktur.
--
-- `bank` jest CZYSTYM KONSUMENTEM faktur (zależy od:
-- core, faktury, odczyt) i NIGDY nie pisze do `kpir_wpis` — wyciąg
-- bankowy nie jest dowodem księgowym (księguje się fakturę, nie
-- przelew). Konsekwencja w schemacie: ta tabela NIE ma kolumny
-- "zaksięgowano" ani nic podobnego — jedyny ślad dopasowania płatności
-- do faktury żyje TUTAJ, jako FK w tym wierszu
-- (`faktura_sprzedazy_id`/`faktura_zakupu_id`); moduł `bank` nigdy nie
-- modyfikuje wierszy `faktura_sprzedazy`/`faktura_zakupu` (zero ALTER
-- na tych tabelach w tej migracji, zero UPDATE w kodzie modułu) —
-- "opłacona" jest więc zawsze WYPROWADZONE przez JOIN, nigdy zapisane
-- powtórnie na fakturze.
--
-- Idempotencja importu (uzasadnienie pełne w `../../bank/README.md`,
-- sekcja "Klucz idempotencji"): `hash_pozycji` to hash treści pozycji
-- (opis, referencje) + data + kwota + saldo bieżące PO transakcji,
-- zawężony do rachunku własnego. Numer referencyjny banku (pole 61
-- MT940 / kolumna CSV) bywa unikalny WYŁĄCZNIE w obrębie jednego
-- wyciągu — bywa zerowany/powtarzany między wyciągami różnych
-- okresów — więc sam nie wystarcza jako klucz idempotencji; stąd hash
-- całej treści zamiast samej referencji.
--
-- Dopasowanie płatności: PROGRAM PROPONUJE, NIE
-- ROZSTRZYGA. `pewnosc_dopasowania='pewne'` jest jedynym stanem, w
-- którym FK jest ustawiane automatycznie (próg opisany w README) —
-- 'niepewne' zostaje z FK=NULL i trafia na listę do ręcznego
-- przejrzenia (`bank.dopasowanie.dopasuj_wszystkie`).

CREATE TABLE IF NOT EXISTS wyciag_pozycja (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rachunek_wlasny TEXT NOT NULL,         -- IBAN rachunku firmowego, którego dotyczy wyciąg
    data_waluty TEXT NOT NULL,             -- 'YYYY-MM-DD' — data waluty/operacji
    data_ksiegowania TEXT,                 -- 'YYYY-MM-DD', gdy bank podaje osobno datę księgowania
    kwota TEXT NOT NULL,                   -- Decimal jako TEXT; dodatnia = wpływ, ujemna = wypływ
    saldo_po TEXT,                         -- Decimal jako TEXT; saldo rachunku PO tej pozycji (składnik klucza idempotencji)
    opis TEXT NOT NULL DEFAULT '',         -- tytuł przelewu / opis operacji, biały znak znormalizowany
    kontrahent_nazwa TEXT,
    kontrahent_rachunek TEXT,              -- IBAN kontrahenta, gdy rozpoznany w opisie/kolumnie banku
    nr_referencyjny_banku TEXT,            -- referencja nadana przez bank — informacyjne, NIE klucz idempotencji (patrz wyżej)
    zrodlo_pliku TEXT NOT NULL,            -- nazwa/ścieżka importowanego pliku (audyt pochodzenia)
    typ_zrodla TEXT NOT NULL CHECK (typ_zrodla IN ('mt940', 'csv')),
    hash_pozycji TEXT NOT NULL UNIQUE,     -- klucz idempotencji — patrz bank/README.md

    -- Dopasowanie: dokładnie jedno z dwóch pól może być wypełnione, oba
    -- NULL = niedopasowane/do ręcznego przejrzenia. Sprzedaż = wpłata
    -- od kontrahenta (kwota > 0), zakup = zapłata dostawcy (kwota < 0).
    faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id),
    faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
    pewnosc_dopasowania TEXT CHECK (pewnosc_dopasowania IN ('pewne', 'niepewne') OR pewnosc_dopasowania IS NULL),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    -- Ograniczenie na poziomie tabeli MUSI stać na końcu (po wszystkich
    -- definicjach kolumn) — taka jest gramatyka SQLite dla CREATE TABLE.
    CHECK (NOT (faktura_sprzedazy_id IS NOT NULL AND faktura_zakupu_id IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_wyciag_pozycja_data_waluty ON wyciag_pozycja (data_waluty);
CREATE INDEX IF NOT EXISTS idx_wyciag_pozycja_dopasowanie_sprzedaz ON wyciag_pozycja (faktura_sprzedazy_id);
CREATE INDEX IF NOT EXISTS idx_wyciag_pozycja_dopasowanie_zakup ON wyciag_pozycja (faktura_zakupu_id);
CREATE INDEX IF NOT EXISTS idx_wyciag_pozycja_pewnosc ON wyciag_pozycja (pewnosc_dopasowania);
