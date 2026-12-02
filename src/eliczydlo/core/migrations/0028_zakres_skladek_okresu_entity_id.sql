-- Migracja 0028: znacznik podmiotu na `zakres_skladek_okresu` (zadanie
-- — luka wykryta przez `test_kazda_tabela_biznesowa_ma_znacznik_
-- podmiotu`, ten sam mechanizm zapadki co przy `wylaczenie_ze_skladki`
-- w migracji 0023).
--
-- `zakres_skladek_okresu` powstała w migracji 0026, w tej samej zmianie co
-- `okres_ubezpieczenia` i `ulga_skladkowa` — obie dostały `entity_id` +
-- wyzwalacz AFTER INSERT (mechanizm z migracji 0016), ale
-- `zakres_skladek_okresu`, wciśnięta między nie, tej kolumny nie
-- dostała. To nie jest tabela techniczna: zakres składek za okres to
-- dana podatnika (czy w marcu podlegał chorobowemu rozstrzyga o prawie
-- do zasiłku), więc test miał rację, odmawiając zzielenienia bez
-- naprawy schematu.
--
-- ISTNIEJĄCE WIERSZE — ŚWIADOMA DECYZJA, NIE SKUTEK UBOCZNY DEFAULT.
--
-- Migracja 0026 mogła już zostać zastosowana na bazie właściciela i
-- zdążyć przyjąć wiersze (formularz kartoteki ubezpieczonych, ekran
-- 22). `ALTER TABLE ... ADD COLUMN ... DEFAULT ''` sam z siebie
-- wypełniłby je pustym znacznikiem — dokładnie tym, czego 
-- miało uniknąć: bazę bez oznaczenia pochodzenia, tylko dlatego, że
-- nikt nie podjął decyzji. Baza jest bazą JEDNEGO podmiotu (migracja
-- 0016 — `entity_id` nie rozdziela danych wewnątrz bazy, tylko znaczy
-- pochodzenie), więc jedyny podmiot, do którego mogły należeć te
-- wiersze, JEST znany — to podmiot zapisany w `podmiot`. Backfill niżej
-- to wypisuje wprost, zamiast zostawiać `entity_id=''` do odkrycia za
-- rok.
--
-- Na ŚWIEŻEJ bazie (test na tym repo, każda nowa instalacja) tabela
-- `podmiot` jest w tym momencie migracji jeszcze pusta — `WHERE EXISTS
-- (SELECT 1 FROM podmiot)` sprawia, że backfill nic wtedy nie robi, a
-- wiersze i tak nie istnieją (tabela dopiero co powstała w 0026 w tej
-- samej sesji migracji). Zapisujące zapewnienie podmiotu
-- (`uslugi.podmiot.zapewnij_podmiot`) i tak biegnie PRZED pierwszym
-- zapisem do księgi.

ALTER TABLE zakres_skladek_okresu ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

-- Wiersze wstawione PRZED tą migracją (pod 0026, zanim ta kolumna w
-- ogóle istniała) mają teraz `entity_id=''` z samego ALTER TABLE —
-- backfill zamienia to na świadome oznaczenie, gdy podmiot już wiadomy.
UPDATE zakres_skladek_okresu
   SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = ''
   AND EXISTS (SELECT 1 FROM podmiot);

-- Ten sam wzorzec co każda inna tabela biznesowa (migracja 0016):
-- wyzwalacz, nie DEFAULT, bo wartość jest różna w każdej instalacji, i
-- żaden INSERT w kodzie aplikacji nie musi o kolumnie pamiętać.
CREATE TRIGGER IF NOT EXISTS trg_zakres_skladek_okresu_entity_id
AFTER INSERT ON zakres_skladek_okresu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zakres_skladek_okresu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
