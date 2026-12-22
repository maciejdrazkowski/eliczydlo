-- Migracja 0356 przebudowuje `rejestr_vat_nabycie_towarow` bez kolumny `srodek_trwaly` z migracji 0321,
-- więc kolumna wraca tutaj w tej samej postaci. Od niej zależy, czy nabycie idzie do K_40/K_41 (środek
-- trwały), czy do K_42/K_43. NULL to brak wyboru: JPK za ten okres odmawia do uzupełnienia
-- (`rejestr-vat nabycie-odliczenie`), bo program nie zgaduje.
ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN srodek_trwaly INTEGER
    CHECK (srodek_trwaly IS NULL OR srodek_trwaly IN (0, 1));
