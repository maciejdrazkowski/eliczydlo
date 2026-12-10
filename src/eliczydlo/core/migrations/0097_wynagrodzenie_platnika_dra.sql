-- Wynagrodzenie płatnika od zasiłków (DRA V.02) ujęte w księgach: jedno ujęcie na DRA.
--
-- Przychód powstaje w dniu otrzymania zapłaty (art. 14 ust. 1i PIT, art. 12 ust. 3e CIT),
-- czyli w dniu złożenia DRA, w której wynagrodzenie potrącono z należnych składek (§ 2-3
-- rozporządzenia z 14.12.1998, Dz.U. 1998 nr 153 poz. 1005). Dlatego ujęcie wiąże się ze
-- złożeniem (`zlozenie`), a nie z samym zapisem pliku.
--
-- `okres` UNIQUE daje idempotencję: drugie odnotowanie tej samej DRA nie księguje po raz drugi.
-- Dokładnie jeden tor: wpis KPiR (JDG) albo dekret (spółka). `przyczyna_braku` zapisuje, dlaczego
-- ujęcia nie ma (miesiąc zamknięty), zamiast cicho go pominąć.
CREATE TABLE IF NOT EXISTS wynagrodzenie_platnika_dra (
    id INTEGER PRIMARY KEY,
    okres TEXT NOT NULL UNIQUE,
    zlozenie_id INTEGER NOT NULL REFERENCES zlozenie (id),
    kwota TEXT NOT NULL,
    data_zdarzenia TEXT NOT NULL,
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
    dekret_id INTEGER REFERENCES dekret (id),
    przyczyna_braku TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (kpir_wpis_id IS NULL OR dekret_id IS NULL),
    CHECK (kpir_wpis_id IS NOT NULL OR dekret_id IS NOT NULL OR przyczyna_braku IS NOT NULL)
);

-- Ten sam wzorzec co każda tabela biznesowa (migracja 0016): znacznik podmiotu wypełnia
-- wyzwalacz, a nie DEFAULT, bo jego wartość jest inna w każdej instalacji.
CREATE TRIGGER trg_wynagrodzenie_platnika_dra_entity_id
AFTER INSERT ON wynagrodzenie_platnika_dra
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wynagrodzenie_platnika_dra
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
