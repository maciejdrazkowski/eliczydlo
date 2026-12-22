-- Korekta zakupu z błędu rachunkowego, której miesiąc kosztu pierwotnego jest zamknięty. Art. 22 ust. 7c ustawy
-- o PIT tej korekty nie obejmuje, a zamkniętego miesiąca program nie zmienia. Wpis korekty idzie w miesiącu
-- otrzymania z kosztem zero, a kwota zmiany kosztu trafia tutaj: wchodzi do kosztów miesiąca `miesiac_pierwotny`
-- w zaliczkach narastająco i do dochodu roku tego miesiąca, dokładnie raz. `kwota` to Decimal zapisany tekstem,
-- ujemna oznacza zmniejszenie kosztu.
-- Wiersz wstawiany przez program dostaje entity_id z podmiotu wyzwalaczem, jak w 0403.

BEGIN;

CREATE TABLE poprawa_kosztu_zakupu (
    id INTEGER PRIMARY KEY,
    kpir_wpis_id INTEGER NOT NULL UNIQUE REFERENCES kpir_wpis (id),
    faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
    miesiac_pierwotny TEXT NOT NULL CHECK (miesiac_pierwotny GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    kwota TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX idx_poprawa_kosztu_zakupu_miesiac ON poprawa_kosztu_zakupu (miesiac_pierwotny);

CREATE TRIGGER trg_poprawa_kosztu_zakupu_entity_id
AFTER INSERT ON poprawa_kosztu_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE poprawa_kosztu_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Rodzaj limitu samochodu zapisany przy zakupie (art. 23 ust. 1 pkt 46, 46a, 47 i 47a ustawy o PIT). Korekta
-- zakupu bierze limit z faktury pierwotnej, więc wpis go niesie. `bez_limitu`: zakup, którego limit nie dotyczy.
-- NULL to wpis sprzed tej migracji: program nie wie, czy limit go dotyczył, i tego nie zgaduje.
ALTER TABLE kpir_wpis ADD COLUMN samochod_rodzaj TEXT
    CHECK (samochod_rodzaj IS NULL OR samochod_rodzaj IN (
        'ubezpieczenie', 'uzywanie_mieszane', 'poza_majatkiem', 'bez_limitu', 'leasing'
    ));

-- Wartość samochodu przyjęta dla ubezpieczenia (pkt 47), potrzebna, by korekta użyła tego samego ułamka.
ALTER TABLE kpir_wpis ADD COLUMN samochod_wartosc_ubezpieczenia TEXT;

COMMIT;
