-- Estoński CIT: podstawa opodatkowania ryczałtem (art. 28m i 28n ustawy o CIT), wpisywana
-- przez człowieka z uchwały albo z dokumentu wypłaty i wydatku. Każdy wiersz to jedna pozycja:
-- podział zysku (lub pokrycie straty) według daty uchwały, albo ukryty zysk i wydatek niezwiązany
-- według daty zdarzenia. Podatek liczy się przy wpisie i zapisuje w wierszu, a termin wpłaty
-- wynika z art. 28t ust. 1 pkt 1 albo 4. Kwoty w groszach.

BEGIN;

CREATE TABLE IF NOT EXISTS estonski_podstawa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'podzielony_zysk', 'pokrycie_strat', 'ukryte_zyski', 'wydatki_niezwiazane'
    )),
    -- Uchwała o podziale albo pokryciu wyniku (podział, pokrycie) albo dzień wypłaty
    -- lub wydatku (ukryte zyski, wydatki). Rok tej daty określa rok podatkowy pozycji.
    data TEXT NOT NULL
        CHECK (data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Rok obrotowy, z którego pochodzi zysk. Wymagany dla podziału i pokrycia (art. 28m ust. 1
    -- pkt 1), w pozostałych przypadkach brak.
    rok_zysku INTEGER CHECK (rok_zysku IS NULL OR rok_zysku BETWEEN 2000 AND 2100),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    -- Należny ryczałt zaokrąglony do pełnych złotych, zapisany przy wpisie.
    ryczalt_grosze INTEGER NOT NULL CHECK (ryczalt_grosze >= 0),
    termin_wplaty TEXT NOT NULL
        CHECK (termin_wplaty GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    zaplacono_grosze INTEGER NOT NULL DEFAULT 0 CHECK (zaplacono_grosze >= 0),
    opis TEXT NOT NULL DEFAULT '',

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    CHECK (
        (rodzaj IN ('podzielony_zysk', 'pokrycie_strat') AND rok_zysku IS NOT NULL)
        OR (rodzaj IN ('ukryte_zyski', 'wydatki_niezwiazane') AND rok_zysku IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_estonski_podstawa_data ON estonski_podstawa (data);

CREATE TRIGGER IF NOT EXISTS trg_estonski_podstawa_entity_id
AFTER INSERT ON estonski_podstawa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE estonski_podstawa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
