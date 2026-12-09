-- Migracja 0086: członek zarządu także u innego płatnika.
--
-- POWÓD. Art. 22 ust. 9 pkt 5 ustawy o PIT wiąże koszty członka zarządu (przychód
-- z art. 13 pkt 7) z kwotą z ust. 2 pkt 1 (250 zł miesięcznie), a przy więcej niż
-- jednym podmiocie z ust. 2 pkt 2: łącznie nie więcej niż 4500 zł za rok podatkowy.
-- Program nie zna przychodów u innego płatnika, więc nie policzy tego limitu.
--
-- ZMIANA. Jedna nowa kolumna na `umowa_placowa`: 1 = członek zarządu jest także
-- u innego płatnika, 0 = nie, NULL = nie dotyczy (rodzaj inny niż powołanie).
-- Dla powołania usługa wymaga wartości przy zapisie i korekcie; wiersz powołania
-- sprzed migracji ma NULL, a lista płac go odmawia, aż wartość zostanie wpisana.
-- CHECK wiąże wartość z rodzajem: pole ustawione tylko dla powołania.

ALTER TABLE umowa_placowa ADD COLUMN zarzad_inny_platnik INTEGER
    CHECK (zarzad_inny_platnik IS NULL
           OR (zarzad_inny_platnik IN (0, 1) AND rodzaj = 'powolanie'));
