-- Migracja 0032: pozycje spisu z natury (remanentu).
--
-- Do tej pory `remanent` (migracja 0003) niósł WYŁĄCZNIE jedną liczbę
-- (`wartosc`) na spis — właściciel wpisywał sumę, program nie miał
-- pojęcia, z czego się składa. Spis z natury z art. 24 ust. 2 ustawy o
-- PIT (i rozporządzenia ws. KPiR, dot. sporządzania spisu) jest
-- dokumentem POZYCYJNYM: nazwa towaru, ilość, cena jednostkowa (wg cen
-- zakupu/nabycia) i wartość — suma z pozycji, nie liczba znikąd. Ta
-- migracja dodaje pozycje jako tabelę PODRZĘDNĄ wobec `remanent`, nie
-- zamiennik jego kolumny `wartosc` — `remanent.wartosc` zostaje
-- JEDYNYM źródłem czytanym przez `kpir.model.wartosc_remanentu`
-- (a przez nią: dochód roczny, pieczęć `zamkniecie_roku`, JPK_PKPiR
-- P_1/P_2, `sprawdz_ciaglosc_remanentow`) — żadne z tych miejsc
-- nie zmienia się tą migracją ani kodem, który po niej pisze pozycje.
-- Pozycje muszą SUMOWAĆ SIĘ do `remanent.wartosc` (pilnowane w
-- `kpir.model`/`kpir.zamkniecie_roku` przy zapisie, nie tylko w GUI) —
-- to jest dokładnie różnica między "dodają się do tej liczby" i
-- "zastępują tę liczbę", której miało to zadanie pilnować.
--
-- Kolumny i `UNIQUE (remanent_id, lp)` wzorem `pozycja_faktury_
-- sprzedazy` (migracja 0004) — ten sam kształt pozycji dokumentu z
-- kolejnością i wartością per wiersz, bez kolumn VAT (spis z natury
-- nie ma stawek — wycena wg cen zakupu, nie sprzedaży).
CREATE TABLE IF NOT EXISTS pozycja_remanentu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    remanent_id INTEGER NOT NULL REFERENCES remanent (id),
    lp INTEGER NOT NULL,

    nazwa TEXT NOT NULL,
    ilosc TEXT NOT NULL,
    jm TEXT NOT NULL DEFAULT 'szt.',
    cena_jednostkowa TEXT NOT NULL,
    wartosc TEXT NOT NULL,

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (remanent_id, lp)
);

-- Ten sam wzorzec co `wyciag_pozycja_bez_dopasowania` (migracja 0031):
-- wyzwalacz, nie DEFAULT — wartość różna w każdej instalacji. Tabela
-- jest tu NOWA (zero wierszy sprzed tej migracji), więc nie ma czego
-- backfillować.
CREATE TRIGGER IF NOT EXISTS trg_pozycja_remanentu_entity_id
AFTER INSERT ON pozycja_remanentu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pozycja_remanentu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
