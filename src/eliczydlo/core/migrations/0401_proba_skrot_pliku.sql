-- Migracja 0401: skrót SHA-256 pliku JPK zapisywany w próbie wysyłki, PRZED żądaniem do bramki.
--
-- Zamknięcie próby numerem referencyjnym (`jpk zamknij-probe --przyjeta`) zapisuje wiersz przyjętej
-- wysyłki w rejestrze złożeń. Ten wiersz niesie skrót pliku, po którym rozpoznaje się ponowną wysyłkę
-- tego samego pliku. Skrót liczony dopiero przy zamknięciu z pliku na dysku mógłby być skrótem pliku,
-- który w międzyczasie się zmienił, więc zapisuje się go w próbie, zanim cokolwiek wyjdzie.
--
-- Wiersze sprzed migracji mają NULL: skrótu nie ma skąd wziąć i program go nie zgaduje.

ALTER TABLE proba_wysylki_jpk ADD COLUMN skrot_pliku TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN skrot_pliku TEXT;
