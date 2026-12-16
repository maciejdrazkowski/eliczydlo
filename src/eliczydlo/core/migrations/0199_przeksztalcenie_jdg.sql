-- Migracja 0199: wpis przekształcenia JDG w spółkę kapitałową (data wpisu do KRS).
--
-- POWÓD. Data wpisu do KRS wyznacza trzy rzeczy: ostatni dzień KPiR JDG (dzień przed wpisem),
-- dzień wykazu i remanentu składników majątku (art. 24 ust. 3f ustawy o PIT) oraz początek ksiąg
-- spółki i stawki CIT (art. 19 ust. 1a pkt 2 ustawy o CIT). Dotąd program nie znał tej daty.
--
-- Tabela ma jeden wiersz na bazę (CHECK id = 1), jak `entity`. Ten sam wpis czyta baza JDG
-- (wykaz, remanent) i baza spółki (księgi od dnia wpisu, 19 % w roku wpisu i następnym), więc
-- jego istnienie nie zależy od formy podmiotu. Zapis idzie przez `uslugi.przeksztalcenie.zapisz`
-- razem z wpisem w dzienniku zdarzeń.

CREATE TABLE przeksztalcenie (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data_wpisu_krs TEXT NOT NULL
        CHECK (data_wpisu_krs GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
);
