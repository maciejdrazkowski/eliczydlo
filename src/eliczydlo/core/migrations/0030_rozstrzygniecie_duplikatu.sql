-- Migracja 0030: rozstrzygnięcia możliwych duplikatów dokumentów.
--
-- `uslugi.dokumenty.mozliwe_duplikaty_okresu`
-- wykrywa PARY dokumentów o zbieżnym (kontrahent_nip, numer_dokumentu)
-- — kandydatów DO OBEJRZENIA, nie wyroki. Duplikaty dokumentów są jedną
-- z blokad zamknięcia miesiąca (`kpir.zamkniecie.zamknij_miesiac`,
-- warunek czytany piętro wyżej w `uslugi.rozliczenie`), ale program nie
-- miał JAK zapisać werdyktu właściciela — ani „to faktycznie ten sam
-- dokument", ani „to dwa różne dokumenty, przestań pytać". Blokada
-- OBCHODZALNA bez trwałego zapisu rozstrzygnięcia i tak wraca przy
-- każdym miesiącu i każdym sprawdzeniu — właściciel nauczyłby się
-- klikać przez nią bez czytania, aż przepuściłby duplikat prawdziwy.
--
-- KLUCZ TO PARA, NIE POJEDYNCZY DOKUMENT. `mozliwe_duplikaty_okresu`
-- grupuje kandydatów po (kontrahent_nip, numer_dokumentu) i zwraca
-- WSZYSTKIE kombinacje par w grupie (`itertools.combinations`) — przy
-- trzech dokumentach o tym samym numerze i kontrahencie to TRZY
-- niezależne pary. Dokument odrzucony jako duplikat A może być
-- prawdziwym duplikatem B: gdyby rozstrzygnięcie siedziało na
-- POJEDYNCZYM dokumencie (np. kolumna w `dokument`), jeden werdykt
-- zamknąłby WSZYSTKIE jego pary naraz, niezależnie od tego, z kim był
-- porównywany. Klucz tej tabeli to więc PARA (dokument_a_id,
-- dokument_b_id), znormalizowana rosnąco (CHECK a < b) — ta sama
-- kolejność, w jakiej `combinations()` już emituje pary z posortowanej
-- listy identyfikatorów, więc normalizacja nie jest tu dodatkową pracą
-- dla wołającego, tylko powtórzeniem porządku, który i tak już panuje.
--
-- NIE DOTYKA TABELI `dokument`. Dokument, na który powołuje się wpis w
-- KPiR, ma zostać nietknięty — kasowanie dowodu księgowego nie jest
-- operacją tego zadania (kontrakt, ekran 28: „nie kasuje
-- dokumentu uznanego za duplikat"). „To duplikat" jest faktem o RELACJI
-- między dwoma wierszami, nie właściwością jednego z nich.
--
-- ROZSTRZYGNIĘCIE MOŻNA ZMIENIĆ. Tabela trzyma AKTUALNY werdykt dla
-- pary (indeks unikalny), nie log — pełną historię zmian niesie
-- `dziennik_zdarzen`, tak jak przy `rachunek_bankowy.domyslny`
-- (migracja 0026). Pomyłkowe kliknięcie nie ma być bez wyjścia: nowe
-- wywołanie `oznacz_duplikat`/`oznacz_nie_duplikat` na tej samej parze
-- NADPISUJE poprzedni werdykt, zamiast wywalać `IntegrityError`.
CREATE TABLE IF NOT EXISTS rozstrzygniecie_duplikatu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    dokument_a_id INTEGER NOT NULL REFERENCES dokument (id),
    dokument_b_id INTEGER NOT NULL REFERENCES dokument (id),

    rozstrzygniecie TEXT NOT NULL
        CHECK (rozstrzygniecie IN ('duplikat', 'nie_duplikat')),

    rozstrzygnieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    -- Więz tabeli, nie kolumny — SQLite (i standard SQL) wymaga, żeby
    -- taki CHECK stał PO wszystkich definicjach kolumn, nie między nimi.
    CHECK (dokument_a_id < dokument_b_id)
);

-- Jedno AKTUALNE rozstrzygnięcie na parę.
CREATE UNIQUE INDEX IF NOT EXISTS uq_rozstrzygniecie_duplikatu_para
    ON rozstrzygniecie_duplikatu (dokument_a_id, dokument_b_id);

-- Ten sam wzorzec co każda inna tabela biznesowa (migracja 0016,
-- naprawione dla `zakres_skladek_okresu` w migracji 0028)
-- — wyzwalacz, nie DEFAULT, bo wartość jest różna w każdej instalacji.
-- Tabela jest tu NOWA (zero wierszy sprzed tej migracji), więc — inaczej
-- niż w 0028 — nie ma czego backfillować.
CREATE TRIGGER IF NOT EXISTS trg_rozstrzygniecie_duplikatu_entity_id
AFTER INSERT ON rozstrzygniecie_duplikatu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rozstrzygniecie_duplikatu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
