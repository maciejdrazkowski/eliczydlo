-- Migracja 0090: zasiłek chorobowy wypłacany przez ZUS (płatnik do 20 zgłoszonych
-- do chorobowego, art. 61 ust. 1 pkt 2 lit. a ustawy zasiłkowej), zgłaszany w ZUSRSA
-- samym kodem i okresem. Zasiłek nie jest wynagrodzeniem z listy płac, więc nie ma
-- liczby dni (III.B p5) ani kwoty (III.B p6) i nie wchodzi do `nieobecnosc_listy_plac`.
--
-- Kod 313 to jedyny obsługiwany w tej wersji. Zasiłek z ubezpieczenia wypadkowego
-- (314) nie ma w tej tabeli wpisu: usługa go odmawia, bo jego próg i zasady nie są
-- ustalone ze źródła.
--
-- Zasiłek musi leżeć w jednym miesiącu należności (tak jak nieobecność listy); wychodzący
-- poza miesiąc wpisuje się osobno, co wymusza usługa.

BEGIN;

CREATE TABLE IF NOT EXISTS nieobecnosc_zus_rsa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Miesiąc należności, tak jak w `lista_plac.miesiac_naleznosci`: daty zasiłku leżą w tym miesiącu
    -- (RRRR-MM). Plik DRA/RSA z tym miesiącem idzie w miesiącu wypłaty.
    miesiac_naleznosci TEXT NOT NULL CHECK (miesiac_naleznosci GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),

    -- Kod świadczenia/przerwy z RSA III.B p2: 313, zasiłek chorobowy z ubezpieczenia
    -- chorobowego (załącznik nr 24 do rozporządzenia z 9.04.2026, Dz.U. 2026 poz. 518, część XI).
    kod_swiadczenia TEXT NOT NULL CHECK (kod_swiadczenia IN ('313')),

    okres_od TEXT NOT NULL CHECK (date(okres_od) IS okres_od),
    okres_do TEXT NOT NULL CHECK (date(okres_do) IS okres_do),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    CHECK (okres_do >= okres_od)
);

CREATE INDEX IF NOT EXISTS idx_nieobecnosc_zus_rsa_umowa
    ON nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci);

CREATE TRIGGER IF NOT EXISTS trg_nieobecnosc_zus_rsa_entity_id
AFTER INSERT ON nieobecnosc_zus_rsa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE nieobecnosc_zus_rsa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
