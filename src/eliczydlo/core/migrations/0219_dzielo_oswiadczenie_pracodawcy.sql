-- Migracja 0219: umowa o dzieło wykonywana na rzecz własnego pracodawcy.
--
-- POWÓD. Art. 8 ust. 2a ustawy o systemie ubezpieczeń społecznych: osoba wykonująca pracę na
-- rzecz pracodawcy, z którym pozostaje w stosunku pracy, w ramach umowy o dzieło zawartej z innym
-- podmiotem, jest dla tego pracodawcy pracownikiem. Płatnik zawierający dzieło tego nie widzi
-- w swojej kartotece, więc pyta wykonawcę.
--
-- ZMIANA. Jedna nowa kolumna na `umowa_placowa`: 1 = dzieło na rzecz własnego pracodawcy,
-- 0 = nie, NULL = brak odpowiedzi (wiersz sprzed migracji albo bez wpisanej odpowiedzi). Usługa
-- wymaga wartości przy zapisie i korekcie umowy o dzieło, a lista płac odmawia NULL i „tak”.
-- CHECK wiąże wartość z rodzajem: pole ustawione tylko dla umowy o dzieło.

ALTER TABLE umowa_placowa ADD COLUMN dzielo_na_rzecz_pracodawcy INTEGER
    CHECK (dzielo_na_rzecz_pracodawcy IS NULL
           OR (dzielo_na_rzecz_pracodawcy IN (0, 1) AND rodzaj = 'umowa_o_dzielo'));
