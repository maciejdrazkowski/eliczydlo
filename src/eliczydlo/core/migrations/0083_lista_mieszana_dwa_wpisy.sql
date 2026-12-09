-- Migracja 0083: lista mieszana (pracownik oraz zlecenie albo zarząd) w dwóch
-- wpisach KPiR.
--
-- Wynagrodzenie pracownika ma koszt w miesiącu należności (art. 22 ust. 6ba
-- u.p.d.o.f.), a zlecenie i członek zarządu w dniu dowodu (art. 22 ust. 6b).
-- Jeden wpis KPiR wiąże jedną datę, więc lista mieszana ma dwa wpisy, każdy
-- z własnym wiązaniem:
--   kpir_wpis_pracownikow_id: wpis wynagrodzeń pracowniczych (dawne kpir_wpis_id),
--   kpir_wpis_zlecenia_id:    wpis zleceń i zarządu.
-- Lista z jednym rodzajem umów wypełnia jedną z tych kolumn. Wiązanie z dekretem
-- ksiąg handlowych nadal wyklucza wiązania KPiR (CHECK z tej migracji i z 0074).
--
-- Data rachunku (opcjonalna, na pozycji zlecenia albo zarządu) jest dowodem
-- kosztu w KPiR. Bez niej dowodem zostaje dzień zatwierdzenia listy (0082).

BEGIN;

ALTER TABLE lista_plac RENAME COLUMN kpir_wpis_id TO kpir_wpis_pracownikow_id;

ALTER TABLE lista_plac ADD COLUMN kpir_wpis_zlecenia_id INTEGER REFERENCES kpir_wpis (id)
    CHECK (kpir_wpis_zlecenia_id IS NULL OR dekret_id IS NULL);

ALTER TABLE pozycja_listy_plac ADD COLUMN data_rachunku TEXT
    CHECK (data_rachunku IS NULL OR date(data_rachunku) IS data_rachunku);

COMMIT;
