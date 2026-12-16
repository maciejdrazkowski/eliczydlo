-- Migracja 0206: prawo do odliczenia VAT przy nabyciu towarów z UE (WNT) i importie towarów (art. 33a).
--
-- Do tej migracji K_42/K_43 szły zawsze z pełnym VAT, a użytkownik nie mógł wskazać ani 50 % z art. 86a,
-- ani proporcji z art. 90, ani braku prawa z art. 88. Kolumna `prawo_do_odliczenia` jest NULL dla wierszy
-- sprzed migracji: program nie zgaduje prawa, więc JPK za okres takiego wiersza odmawia, dopóki człowiek
-- go nie uzupełni (`rejestr-vat nabycie-odliczenie`). Podatek należny (K_24, K_26) się nie zmienia.
--
-- `vat_do_odliczenia_pln` to VAT wchodzący do K_43 po prawie do odliczenia. Przy 'brak' zostaje NULL,
-- bo wtedy nic nie wchodzi do K_42/K_43. Liczy go ta sama reguła co przy zakupie (`rejestr_vat.model.vat_nieodliczony`).

BEGIN;

ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN prawo_do_odliczenia TEXT
    CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak'));

ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN proporcja_odliczenia TEXT
    CHECK (proporcja_odliczenia IS NULL OR prawo_do_odliczenia = 'czesciowe');

ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN vat_do_odliczenia_pln TEXT;

COMMIT;
