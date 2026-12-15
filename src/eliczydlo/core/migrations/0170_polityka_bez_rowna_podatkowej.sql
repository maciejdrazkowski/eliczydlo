-- Amortyzacja bilansowa równa podatkowej nie może być zapisana w polityce
-- rachunkowości spółki kapitałowej: UoR art. 32 ust. 7 wpuszcza przepisy
-- podatkowe do odpisów jednostki mikro i małej, a ust. 8 pkt 2 wyłącza tę
-- możliwość dla spółek kapitałowych.
--
-- Wiersze zapisane wcześniej zostają w tabeli, bo zamknięte okresy i
-- sprawozdania czytają je także po zmianie reguł. Odrzucany jest zapis nowego
-- wiersza i zmiana kolumny na tę wartość, nic więcej.
--
-- Wyzwalacze zamiast nowego CHECK: SQLite nie zmienia CHECK bez przebudowy
-- tabeli, a przebudowa tabeli polityki dotknęłaby historii. `UPDATE OF`
-- ogranicza wyzwalacz do kolumny amortyzacji, więc domknięcie poprzedniej
-- polityki (zmiana `obowiazuje_do`) przechodzi także dla starego wiersza.

CREATE TRIGGER IF NOT EXISTS trg_polityka_amortyzacja_nie_rowna_insert
BEFORE INSERT ON polityka_rachunkowosci
WHEN NEW.amortyzacja_bilansowa = 'rowna_podatkowej'
BEGIN
    SELECT RAISE(ABORT, 'polityka rachunkowości: amortyzacja bilansowa równa podatkowej jest niedozwolona dla spółki kapitałowej (UoR art. 32 ust. 7 i 8 pkt 2)');
END;

CREATE TRIGGER IF NOT EXISTS trg_polityka_amortyzacja_nie_rowna_update
BEFORE UPDATE OF amortyzacja_bilansowa ON polityka_rachunkowosci
WHEN NEW.amortyzacja_bilansowa = 'rowna_podatkowej'
BEGIN
    SELECT RAISE(ABORT, 'polityka rachunkowości: amortyzacja bilansowa równa podatkowej jest niedozwolona dla spółki kapitałowej (UoR art. 32 ust. 7 i 8 pkt 2)');
END;
