-- Podstawa wymiaru Małego ZUS Plus na rok kalendarzowy (art. 18c ust. 3 u.s.u.s.:
-- podstawę ubezpieczony „ustala na dany rok kalendarzowy”, mnożąc dochód roku
-- poprzedniego przez współczynnik 0,5). Dotąd jedna kwota wisiała na okresie
-- ubezpieczenia (`okres_ubezpieczenia.podstawa_deklarowana`, migracja 0056), więc
-- po 1 stycznia program liczył ją po cichu z roku, w którym ją wpisano: okresu
-- nie dało się zamknąć ani poprawić, a nowej podstawy nie było gdzie wpisać.
--
-- Jeden wiersz na parę (właściciel, rok). Brak wiersza na rok to odmowa zaliczki
-- i DRA za miesiące tego roku, z nazwą polecenia, które go wpisuje
-- (`podatki podstawa-mzp`). Kwota idzie napisem dziesiętnym z dwoma miejscami
-- (konwencja kwot programu: TEXT, nigdy REAL), tak jak `podstawa_deklarowana`.
--
-- CZEGO TU CELOWO NIE MA: sprawdzenia widełek art. 18c ust. 2 ani dodatniości
-- kwoty. To jest reguła warstwy usług (`podatki.ubezpieczenie.zapisz_podstawe_mzp`),
-- bo zależy od reguł, a nie od samej tabeli.

CREATE TABLE IF NOT EXISTS podstawa_mzp_roku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    rok INTEGER NOT NULL
        CHECK (rok BETWEEN 2000 AND 2100),

    kwota TEXT NOT NULL
        CHECK (kwota GLOB '[0-9]*[0-9].[0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (ubezpieczony_id, rok)
);

CREATE TRIGGER IF NOT EXISTS trg_podstawa_mzp_roku_entity_id
AFTER INSERT ON podstawa_mzp_roku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE podstawa_mzp_roku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Przeniesienie istniejących okresów Małego ZUS Plus (kody 05 90 i 05 92).
-- Kwota trafia na rok, w którym okres się zaczyna. Gdy okresy tego samego roku
-- mają RÓŻNE kwoty, roku nie przenosimy: wiersza nie ma, więc program poprosi
-- o wpisanie podstawy zamiast wybierać jedną z nich. Okresy zostają nietknięte,
-- więc istniejące zapisy działają dalej dla swojego roku.
INSERT INTO podstawa_mzp_roku (ubezpieczony_id, rok, kwota)
SELECT o.ubezpieczony_id,
       CAST(substr(o.obowiazuje_od, 1, 4) AS INTEGER),
       MIN(o.podstawa_deklarowana)
  FROM okres_ubezpieczenia AS o
 WHERE substr(o.kod_tytulu, 1, 4) IN ('0590', '0592')
   AND o.podstawa_deklarowana IS NOT NULL
 GROUP BY o.ubezpieczony_id, substr(o.obowiazuje_od, 1, 4)
HAVING COUNT(DISTINCT o.podstawa_deklarowana) = 1;
