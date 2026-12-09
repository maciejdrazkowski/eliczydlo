-- Migracja 0068: środek trwały powiązany z fakturą zakupu.
--
-- POWÓD. Pozycja skrzynki „środek powyżej progu do przyjęcia” zamykała się
-- dopasowaniem po wartości i dacie. Wartość początkowa środka obejmuje koszty
-- dodatkowe (transport, montaż; art. 22g ust. 1 ustawy o PIT), więc poprawnie
-- przyjęty środek zwykle ma inną wartość niż faktura, a środek z innego
-- źródła o tej samej kwocie zamykał pozycję cudzym wpisem. Zamykanie idzie
-- więc po jawnym powiązaniu: środek wskazuje fakturę, której jest kosztem.
--
-- ZMIANA. Jedna nowa kolumna na `srodek_trwaly` (ALTER, bez przebudowy tabeli
-- z dziećmi: `kpir_srodek_trwaly_odpis`, `plan_odpisow`, `plan_amortyzacji`).
-- Klucz obcy na `faktura_zakupu` i częściowy unikalny indeks: jedna faktura
-- zakupu jest kosztem co najwyżej jednego środka, a jeden środek wskazuje co
-- najwyżej jedną fakturę. NULL = środek bez faktury w programie (przyjęty ręcznie).
--
-- Migracja 0068 jest zarezerwowana dla tej gałęzi (kontrola 2 wskazała numer).

ALTER TABLE srodek_trwaly ADD COLUMN faktura_zakupu_id INTEGER
    REFERENCES faktura_zakupu (id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_srodek_trwaly_faktura_zakupu
    ON srodek_trwaly (faktura_zakupu_id)
    WHERE faktura_zakupu_id IS NOT NULL;
