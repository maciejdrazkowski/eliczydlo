-- Migracja 0008: — zamknięcie roku KPIR (remanent końcowy na
-- 31.12, walidacja kompletności, blokada edycji roku, dane do
-- PIT-36L/JPK_PKPiR).
--
-- Remanent końcowy korzysta z ISTNIEJĄCEJ tabeli `remanent` (migracja
-- 0003) — jej CHECK już dopuszcza typ='koncowy'
-- (`CHECK (typ IN ('poczatkowy', 'koncowy'))`), więc ta migracja NIE
-- rusza `remanent` ani `kpir_wpis`. `kpir_wpis_id` w `remanent` zostaje
-- NULL dla remanentu końcowego — w odróżnieniu od początkowego (pozycja
-- nr 1 księgi), remanent końcowy nie jest osobnym wpisem KPIR w tym
-- programie: koryguje dochód roczny bezpośrednio (art. 24 ust. 2 ustawy
-- o PIT), nie jest kwotą przychodu ani kosztu w żadnej kolumnie 9-16.
--
-- Jedyna nowa tabela to `zamkniecie_roku` — odpowiednik roczny
-- `zamkniecie_miesiaca` (migracja 0003): suma kontrolna + wyliczony
-- dochód roczny, zapisywane raz przy zamknięciu roku (kpir.zamkniecie_
-- roku.zamknij_rok), przed czym wymagana jest pełna kompletność
-- (wszystkie miesiące zamknięte, oba remanenty obecne).

CREATE TABLE IF NOT EXISTS zamkniecie_roku (
    rok INTEGER PRIMARY KEY,
    zamknieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    suma_kontrolna TEXT NOT NULL,
    dochod_roczny TEXT NOT NULL,
    remanent_poczatkowy TEXT NOT NULL,
    remanent_koncowy TEXT NOT NULL
);
