-- Migracja 0196: ulga na złe długi (art. 18f CIT) — ewidencja wpisów człowieka.
--
-- POWÓD. Korekta z art. 18f zmienia dochód podatkowy dwa razy: zwiększeniem (dłużnik) albo
-- zmniejszeniem (wierzyciel) po 90. dniu od terminu płatności, i drugi raz po zapłacie.
-- Obie korekty są wierszami `roznica_podatkowa`, więc zaliczka i zeznanie liczą je same. Ta
-- tabela wiąże wiersz korekty z rozrachunkiem, z którego powstał, i pilnuje, że etap nie
-- powtórzy się dla tego samego rozrachunku.
--
--   * etap = 'dzien_90': korekta na dzień 90. po terminie (art. 18f ust. 1 pkt 1 i 2),
--     tylko dla rozrachunku, który wtedy jeszcze nie był zapłacony;
--   * etap = 'rozliczenie': korekta odwrotna w dniu zapłaty (art. 18f ust. 7 i 8), tylko
--     gdy rozrachunek jest już w całości rozliczony.
--
-- Wiersz nie zmienia się po zapisie: korekta jest częścią dowodu podatkowego. Usunięcie
-- wiersza `roznica_podatkowa` (`cit roznica usun`) kasuje też wpis tutaj przez CASCADE.
CREATE TABLE IF NOT EXISTS zly_dlug_cit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
    etap TEXT NOT NULL CHECK (etap IN ('dzien_90', 'rozliczenie')),
    roznica_id INTEGER NOT NULL UNIQUE REFERENCES roznica_podatkowa (id) ON DELETE CASCADE,
    data_ujecia TEXT NOT NULL,             -- 'YYYY-MM-DD'

    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (rozrachunek_id, etap)
);

CREATE TRIGGER IF NOT EXISTS trg_zly_dlug_cit_niezmienny_update
BEFORE UPDATE ON zly_dlug_cit
BEGIN
    SELECT RAISE(ABORT, 'Wpis ulgi na złe długi jest częścią dowodu podatkowego i nie zmienia się po zapisie.');
END;
