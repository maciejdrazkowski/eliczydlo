-- Migracja 0048: zamknięcie umowy albo polisy.
--
-- Do tej migracji Skrzynka pokazywała umowę tylko w oknie
-- `[dziś, dziś + próg)`: dzień po wygaśnięciu pozycja znikała, choć
-- nikt jej nie odnowił ani nie wypowiedział — okres bez ochrony polisy
-- zaczynał się w ciszy. Od teraz umowa wygasła zostaje w Skrzynce
-- („wygasła N dni temu”), dopóki właściciel jej nie zamknie poleceniem
-- `umowy zamknij --id N`.
--
-- `zamknieta_dnia` NULL = umowa otwarta. Data zamiast znacznika 0/1:
-- `umowy lista` pokazuje, kiedy zamknięto, a wiersz sam to mówi bez
-- szukania w dzienniku. Zapis daty pilnowany jak `data_wygasniecia`
-- w 0044 (`coalesce`, bo `date()` daje NULL dla napisu, który datą nie
-- jest).
--
-- Dodanie kolumny nie wymaga przebudowy tabeli: istniejące wiersze
-- dostają NULL, czyli „otwarta” — tak jak było przed migracją.

ALTER TABLE umowa ADD COLUMN zamknieta_dnia TEXT
    CHECK (zamknieta_dnia IS NULL
           OR coalesce(date(zamknieta_dnia) = zamknieta_dnia, 0));
