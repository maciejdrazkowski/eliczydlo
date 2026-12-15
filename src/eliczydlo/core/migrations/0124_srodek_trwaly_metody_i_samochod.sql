-- Migracja 0124: metody amortyzacji, kategoria samochodu osobowego i składnik używany.
--
-- Przebudowa `srodek_trwaly`, bo CHECK na `metoda_amortyzacji` z migracji 0003 dopuszcza
-- wyłącznie 'liniowa' i SQLite nie zmienia CHECK-a przez ALTER. Przebudowa idzie wg
-- standardowej procedury: nowa tabela, przepisanie wierszy, usunięcie starej, zmiana nazwy.
-- Odtworzone bez zmian względem stanu sprzed migracji (sprawdzone na schemacie): kolumny,
-- CHECK-i z 0003/0023/0035, klucze obce na `kpir_wpis` i `faktura_zakupu`, wyzwalacz
-- `trg_srodek_trwaly_entity_id` (0016) i indeksy z 0026 i 0068. Odpisy wskazujące na
-- `srodek_trwaly` po nazwie przechodzą na nową tabelę bez zmiany wierszy.
--
-- Nowe kolumny:
--   * `kategoria_samochodu` — lit. a, b albo c art. 23 ust. 1 pkt 4 ustawy o PIT. NULL dla
--     wszystkich składników innych niż samochód; dla samochodu osobowego o wartości
--     powyżej 100 000 zł odpis wymaga kategorii (decyzja w `kpir.srodki_trwale`).
--   * `uzywany` — 1 dla środka używanego albo ulepszonego przed wprowadzeniem do ewidencji
--     (art. 22j), 0 dla nowego. Od tego zależy najkrótszy dopuszczalny okres amortyzacji.
-- Istniejące wiersze dostają kategorię NULL i `uzywany` = 0, bez zgadywania.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE srodek_trwaly_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL,
    kst TEXT NOT NULL,
    data_przyjecia TEXT NOT NULL,
    wartosc_poczatkowa TEXT NOT NULL,
    metoda_amortyzacji TEXT NOT NULL DEFAULT 'liniowa'
        CHECK (metoda_amortyzacji IN ('liniowa', 'degresywna', 'jednorazowa')),
    stawka_amortyzacji_roczna TEXT NOT NULL,  -- np. '0.20' = 20%/rok
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    rodzaj_skladnika TEXT
        CHECK (rodzaj_skladnika IN ('srodek_trwaly', 'wnip')),
    data_nabycia TEXT,
    sposob_nabycia TEXT
        CHECK (sposob_nabycia IN ('S', 'D', 'N', 'W', 'F', 'I')),
    dokument_przyjecia TEXT,
    data_zbycia TEXT,
    przyczyna_zbycia TEXT
        CHECK (przyczyna_zbycia IN ('S', 'X', 'K', 'D', 'N', 'I')),
    dokument_zbycia TEXT,
    kpir_wpis_zbycia_id INTEGER REFERENCES kpir_wpis (id),
    numer_inwentarzowy TEXT
        CHECK (numer_inwentarzowy IS NULL OR trim(numer_inwentarzowy) <> ''),
    opis TEXT,
    lokalizacja TEXT,
    miejsce_uzytkowania TEXT,
    osoba_odpowiedzialna TEXT,
    stan_techniczny TEXT,
    numer_rejestracyjny TEXT,
    numer_vin TEXT
        CHECK (numer_vin IS NULL OR trim(numer_vin) <> ''),
    stawka_amortyzacji_bilansowa TEXT,
    faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
    kategoria_samochodu TEXT
        CHECK (kategoria_samochodu IS NULL OR kategoria_samochodu IN ('a', 'b', 'c')),
    uzywany INTEGER NOT NULL DEFAULT 0 CHECK (uzywany IN (0, 1))
);

INSERT INTO srodek_trwaly_nowa (
    id, nazwa, kst, data_przyjecia, wartosc_poczatkowa, metoda_amortyzacji,
    stawka_amortyzacji_roczna, utworzono_ts, entity_id, rodzaj_skladnika, data_nabycia,
    sposob_nabycia, dokument_przyjecia, data_zbycia, przyczyna_zbycia, dokument_zbycia,
    kpir_wpis_zbycia_id, numer_inwentarzowy, opis, lokalizacja, miejsce_uzytkowania,
    osoba_odpowiedzialna, stan_techniczny, numer_rejestracyjny, numer_vin,
    stawka_amortyzacji_bilansowa, faktura_zakupu_id
)
SELECT
    id, nazwa, kst, data_przyjecia, wartosc_poczatkowa, metoda_amortyzacji,
    stawka_amortyzacji_roczna, utworzono_ts, entity_id, rodzaj_skladnika, data_nabycia,
    sposob_nabycia, dokument_przyjecia, data_zbycia, przyczyna_zbycia, dokument_zbycia,
    kpir_wpis_zbycia_id, numer_inwentarzowy, opis, lokalizacja, miejsce_uzytkowania,
    osoba_odpowiedzialna, stan_techniczny, numer_rejestracyjny, numer_vin,
    stawka_amortyzacji_bilansowa, faktura_zakupu_id
FROM srodek_trwaly;

DROP TABLE srodek_trwaly;
ALTER TABLE srodek_trwaly_nowa RENAME TO srodek_trwaly;

CREATE TRIGGER IF NOT EXISTS trg_srodek_trwaly_entity_id
AFTER INSERT ON srodek_trwaly
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE srodek_trwaly
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE UNIQUE INDEX IF NOT EXISTS idx_srodek_trwaly_faktura_zakupu
    ON srodek_trwaly (faktura_zakupu_id)
    WHERE faktura_zakupu_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_srodek_trwaly_lokalizacja
    ON srodek_trwaly (lokalizacja);

CREATE UNIQUE INDEX IF NOT EXISTS uq_srodek_trwaly_numer_inwentarzowy
    ON srodek_trwaly (numer_inwentarzowy)
    WHERE numer_inwentarzowy IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_srodek_trwaly_numer_vin
    ON srodek_trwaly (numer_vin)
    WHERE numer_vin IS NOT NULL;

COMMIT;

PRAGMA foreign_keys = ON;
