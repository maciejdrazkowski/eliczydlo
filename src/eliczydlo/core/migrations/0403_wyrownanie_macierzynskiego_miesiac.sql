-- Wyrównanie do 100 % za urlop macierzyński (art. 31 ust. 4) jest kwotą zasiłku, którego dotyczy: idzie na listę
-- płac za miesiąc, w którym wniosek został zapisany. Kolumna `wyrownanie_macierzynskiego` (migracja 0267) trzyma
-- kwotę na wierszu 311 z pierwszego roku życia dziecka; ta kolumna trzyma miesiąc należności listy, na którą ta
-- kwota wchodzi. NULL oznacza brak wyrównania. Wpisy sprzed tej migracji mają NULL, bo wyrównania nie liczyły.
ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN wyrownanie_miesiac_naleznosci TEXT
    CHECK (
        wyrownanie_miesiac_naleznosci IS NULL
        OR wyrownanie_miesiac_naleznosci GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'
    );
