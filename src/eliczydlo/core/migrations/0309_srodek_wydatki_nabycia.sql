-- Migracja 0309: wydatki na nabycie składnika, osobno od wartości początkowej (art. 24 ust. 3a PIT).
--
-- Wykaz na dzień zakończenia działalności podaje wydatki na nabycie. Wartość początkowa nie jest
-- wydatkiem, gdy składnik przyszedł w darowiźnie albo spadkiem, więc program nie może jej tu
-- podstawiać.
--
-- Kolumna dodana przez ALTER: istniejące wiersze dostają NULL, czyli „nieznane”. Program nie
-- wypełnia jej wstecznie, bo nie wie, czy składnik był kupiony, czy przyszedł inaczej. Wykaz
-- odmawia, dopóki kwota nie zostanie uzupełniona poleceniem `uzupelnij`.

ALTER TABLE srodek_trwaly ADD COLUMN wydatki_nabycia TEXT;
