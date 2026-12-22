-- Migracja 0087: nkup składek płatnika i jego odwrócenie wiązane po identyfikatorze.
--
-- POWÓD. Odwrócenie nkup (wpłata po terminie, która domyka należne DRA) znajdowało
-- nkup przez `LIKE` na opisie „nkup: składki płatnika za … (DRA RRRR-MM) …”. Ręczna
-- zmiana opisu odbierała odwrócenie, a opis pasujący do wzorca mógł wskazać zapis z
-- innej DRA. Opis jest tekstem dla człowieka, a wiązanie ma być kluczem.
--
-- ZMIANA. Dwie nowe tabele obok `roznica_podatkowa`; wiersze korekt się nie zmieniają.
--   `nkup_dra`: wiersz nkup składek płatnika ↔ identyfikator DRA (okres RRRR-MM).
--     Jeden nkup na DRA. Nkup wpisany ręcznie przez `cit roznica dodaj` wiersza tu nie ma.
--   `odwrocenie_nkup`: wiersz odwrócenia ↔ nkup, który odwraca. Jedno odwrócenie na nkup.
--
-- DLACZEGO OSOBNE TABELE, a nie kolumna w `roznica_podatkowa`. Wyzwalacze migracji 0037
-- odmawiają UPDATE wierszy w zamkniętym okresie. Wiązanie nie zmienia kwoty ani daty
-- korekty, ale kolumna wymagałaby UPDATE wierszy sprzed migracji, także w zamkniętych
-- okresach. Osobna tabela wiąże bez dotykania ewidencji.
--
-- WIERSZE SPRZED MIGRACJI. Wiązanie wyciągane jest z opisu, który program pisał sam (ten
-- sam wzorzec, co dotąd w `LIKE`). Wiersz, którego opis nie pasuje, zostaje bez wiązania:
-- program nie zgaduje DRA.
--
-- USUWANIE. Nkup, który ma odwrócenie, nie usuwa się: klucz `nkup_roznica_id` blokuje
-- (NO ACTION), bo odwrócenie zostałoby bez nkup. Nkup bez odwrócenia usuwa się wraz z
-- wiązaniem. Odwrócenie usunięte zdejmuje własne wiązanie (CASCADE).

CREATE TABLE nkup_dra (
    roznica_id INTEGER PRIMARY KEY REFERENCES roznica_podatkowa (id) ON DELETE CASCADE,

    dra_okres TEXT NOT NULL UNIQUE
        CHECK (dra_okres GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),

    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE odwrocenie_nkup (
    roznica_id INTEGER PRIMARY KEY REFERENCES roznica_podatkowa (id) ON DELETE CASCADE,

    nkup_roznica_id INTEGER NOT NULL UNIQUE REFERENCES nkup_dra (roznica_id),

    entity_id TEXT NOT NULL DEFAULT ''
);

-- Rodzaj wiersza jest częścią kontraktu wiązania: DRA wiąże tylko nkup, odwrócenie
-- tylko korektę „koszt spoza ksiąg”. Bez tego wyzwalacza można by związać z DRA
-- przychód i odwrócić go nkupem z innej DRA.
CREATE TRIGGER trg_nkup_dra_rodzaj_insert
BEFORE INSERT ON nkup_dra
WHEN (SELECT rodzaj FROM roznica_podatkowa WHERE id = NEW.roznica_id) IS NOT 'nkup'
BEGIN
    SELECT RAISE(ABORT, 'Z DRA wiąże się wyłącznie korektę rodzaju nkup.');
END;

CREATE TRIGGER trg_odwrocenie_nkup_rodzaj_insert
BEFORE INSERT ON odwrocenie_nkup
WHEN (SELECT rodzaj FROM roznica_podatkowa WHERE id = NEW.roznica_id) IS NOT 'koszt_podatkowy_spoza_ksiag'
BEGIN
    SELECT RAISE(ABORT, 'Odwrócenie nkup to korekta rodzaju koszt spoza ksiąg.');
END;

-- Ten sam wzorzec co każda tabela biznesowa (migracja 0016): wartość znacznika podmiotu
-- jest różna w każdej instalacji, więc wypełnia ją wyzwalacz, a nie DEFAULT.
CREATE TRIGGER trg_nkup_dra_entity_id
AFTER INSERT ON nkup_dra
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE nkup_dra
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_odwrocenie_nkup_entity_id
AFTER INSERT ON odwrocenie_nkup
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE odwrocenie_nkup
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Wiązanie wierszy sprzed migracji. Wzorzec opisu to ten sam, który program pisał od
-- migracji 0037 i którego dotąd szukało `LIKE`. Nkup bez pasującego opisu (np. ręczny,
-- z `cit roznica dodaj`) zostaje bez wiązania. Odwrócenie bez nkup o tym samym DRA
-- też zostaje bez wiązania. Dwa wiersze z tym samym DRA (drugi wpisany ręcznie tym samym zdaniem) nie mogą
-- zatrzymać aktualizacji na UNIQUE: wiąże się wcześniejszy, a późniejszy zostaje jak każda różnica ręczna.
INSERT INTO nkup_dra (roznica_id, dra_okres, entity_id)
SELECT MIN(id), substr(opis, instr(opis, '(DRA ') + 5, 7), entity_id
  FROM roznica_podatkowa
 WHERE rodzaj = 'nkup'
   AND opis LIKE 'nkup: składki płatnika za % (DRA ____-__) nieopłacone w terminie %'
 GROUP BY substr(opis, instr(opis, '(DRA ') + 5, 7);

INSERT INTO odwrocenie_nkup (roznica_id, nkup_roznica_id, entity_id)
SELECT MIN(o.id), n.roznica_id, o.entity_id
  FROM roznica_podatkowa AS o
  JOIN nkup_dra AS n
    ON n.dra_okres = substr(o.opis, instr(o.opis, '(DRA ') + 5, 7)
 WHERE o.rodzaj = 'koszt_podatkowy_spoza_ksiag'
   AND o.opis LIKE 'odwrócenie nkup: %(DRA ____-__)%'
 GROUP BY n.roznica_id;
