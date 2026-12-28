-- Źródło proporcji art. 90 przy prawie `pelne` albo `brak`, czyli proporcji 100 % albo 0 %. Korekta roczna
-- czyta je razem z częściowym prawem, więc bez tej kolumny zakup z pełnym odliczeniem wypada z korekty.
-- NULL znaczy „nie podano”. Wiersze zapisane przed tą migracją dostają NULL: ich źródła program nie zgaduje z prawa.

ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN podstawa_proporcji TEXT
    CHECK (podstawa_proporcji IS NULL OR podstawa_proporcji IN ('art90', 'szacunek_ust8'));
