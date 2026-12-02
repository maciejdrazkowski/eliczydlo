-- Migracja 0031: ręczne rozstrzygnięcie "brak dopasowania" dla pozycji
-- wyciągu bankowego.
--
-- `bank.dopasowanie` miał dotąd tylko `pozycje_nierozliczone` (czysty
-- odczyt) i `dopasuj_wszystkie` (automat, zapisuje WYŁĄCZNIE 'pewne').
-- Program nazywał niepewność (`WierszDoPrzejrzenia`, CLI: "niepewne
-- zostają do ręcznego przejrzenia") i nie dawał żadnego sposobu jej
-- zdjąć. Rozstrzygnięcie NIEPEWNEJ pozycji to DWIE różne czynności:
-- (1) powiązanie z konkretnym kandydatem — obsłużone wprost przez
-- istniejące kolumny `wyciag_pozycja.faktura_sprzedazy_id` /
-- `faktura_zakupu_id`, zapis identyczny co przy automatycznym 'pewne';
-- (2) stwierdzenie, że ŻADEN kandydat nie pasuje — a to NIE JEST
-- "nic nie rób". Bez trwałego zapisu ta sama pozycja wracałaby do
-- listy przejrzenia w nieskończoność, więc właśnie tę drugą czynność
-- niesie ta migracja.
--
-- Osobna tabela, nie nowa wartość CHECK na `pewnosc_dopasowania`
-- (migracja 0007: `CHECK (pewnosc_dopasowania IN ('pewne','niepewne')
-- OR ... IS NULL)`) — z dwóch powodów. Po pierwsze, poszerzenie CHECK
-- w SQLite wymaga przebudowy całej tabeli (ten sam rodzaj operacji, co
-- w migracji 0029 po cichu zgubiła znacznik podmiotu na `wplata` —
-- ryzyko nieproporcjonalne do tego zadania). Po drugie, "brak
-- dopasowania" nie jest stopniem pewności ŻADNEGO dopasowania — jest
-- faktem o TYM, że dopasowania nie ma wcale, więc miejsce na niego nie
-- jest kolumną opisującą znalezioną fakturę, tylko osobnym wierszem.
--
-- JEDNO AKTUALNE rozstrzygnięcie na pozycję (indeks unikalny) — ten sam
-- wzorzec co `rozstrzygniecie_duplikatu` (migracja 0030): pełną
-- historię niesie `dziennik_zdarzen`, ta tabela trzyma wyłącznie stan
-- bieżący. `dopasuj_wszystkie()` i `pozycje_nierozliczone()`
-- mają obie pomijać pozycję z wpisem tutaj — ręczna decyzja
-- nie ma być nadpisywana ani ponownie proponowana przy kolejnym
-- automatycznym przebiegu.
CREATE TABLE IF NOT EXISTS wyciag_pozycja_bez_dopasowania (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),

    rozstrzygnieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_wyciag_pozycja_bez_dopasowania_pozycja
    ON wyciag_pozycja_bez_dopasowania (pozycja_id);

-- Ten sam wzorzec co każda inna tabela biznesowa (migracja 0016,
-- naprawione dla `zakres_skladek_okresu` w migracji 0028) — wyzwalacz,
-- nie DEFAULT, bo wartość jest różna w każdej instalacji. Tabela jest
-- tu NOWA (zero wierszy sprzed tej migracji), więc nie ma czego
-- backfillować.
CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_bez_dopasowania_entity_id
AFTER INSERT ON wyciag_pozycja_bez_dopasowania
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyciag_pozycja_bez_dopasowania
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
