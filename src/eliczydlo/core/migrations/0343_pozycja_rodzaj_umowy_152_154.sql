-- Migracja 0343: rodzaj umowy zapisany na pozycji listy w chwili naliczenia, brutto z praw autorskich, oznaczenia
-- OSS i WSTO_EE w rejestrze VAT sprzedaży oraz data zakończenia identyfikacji w OSS.
--
-- PIT-11 i PIT-8AR czytały rodzaj umowy z bieżącej karty, więc po zatwierdzeniu listy zmiana karty zmieniała
-- deklarację za miniony rok. Od tej migracji zapis pozycji (`place.lista.wstaw_pozycje`) wpisuje rodzaj, a odczyty
-- biorą go stąd. Punkt zwolnienia z art. 21 ust. 1 pkt 152–154 stoi na pozycji od migracji 0302
-- (`rodzaj_152_154`).
--
-- Pozycje sprzed migracji dostają rodzaj z karty TYLKO wtedy, gdy `dziennik_zdarzen` nie pokazuje dla tej umowy
-- zmiany rodzaju (`umowa_placowa_skorygowana`, pole `rodzaj` w `dane_przed` i `dane_po`). Korekta zapisuje rodzaj
-- w dzienniku od pierwszej wersji (5566d40ca), a jedyny zapis `umowa_placowa.rodzaj` to
-- `place.kartoteka.aktualizuj_umowe`, więc brak takiego wpisu znaczy, że karta pokazuje rodzaj z chwili naliczenia.
-- Pozostałe pozycje zostają NULL: PIT-11 i PIT-8AR za rok z taką pozycją odmawiają i podają polecenie
-- `place lista pozycja-rodzaj`, którym właściciel wpisuje rodzaj z dokumentów. Zatwierdzonej kwoty to nie zmienia.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN rodzaj_umowy TEXT
    CHECK (rodzaj_umowy IS NULL OR rodzaj_umowy IN ('umowa_o_prace', 'umowa_zlecenia', 'powolanie', 'umowa_o_dzielo'));

-- Brutto z praw autorskich pozycji (PIT-11 P_34 w wierszu 1). Pozycje sprzed migracji nie mają rodzaju umowy,
-- więc PIT-11 i tak je odrzuca; 0 w nich nie jest zgadywaniem.
ALTER TABLE pozycja_listy_plac ADD COLUMN autorskie TEXT NOT NULL DEFAULT '0'
    CHECK (autorskie GLOB '[0-9]*');

-- Rejestr VAT sprzedaży: `oss_procedura` = 1, gdy cała faktura idzie w procedurze OSS w kraju konsumenta
-- (§ 10 ust. 1 pkt 3 rozporządzenia): wiersz nie ma kwot K i jest poza JPK. `wsto_ee` = 1, gdy WSTO/TBE zostaje
-- w ewidencji po polskiej stawce (oznaczenie procedury WSTO_EE, § 10 ust. 4 pkt 2a). Wiersze sprzed migracji mają 0.
ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN oss_procedura INTEGER NOT NULL DEFAULT 0
    CHECK (oss_procedura IN (0, 1));

ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN wsto_ee INTEGER NOT NULL DEFAULT 0
    CHECK (wsto_ee IN (0, 1));

-- Netto w złotych pozycji OSS wyjętych z K_xx przy zasileniu (to, co `wynik_zasilenia_sprzedaz` pomija w `sumy`).
-- Uzgodnienie KPiR z JPK i proporcja art. 90 czytają ją z wiersza, a nie z dat rejestracji. Wiersze sprzed migracji
-- mają 0: ich K_11 zostaje, jak zapisano w JPK, a OSS nie liczy się w nich drugi raz.
ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN oss_netto TEXT NOT NULL DEFAULT '0';

-- Data zakończenia identyfikacji w OSS: pierwszy dzień bez rejestracji (sprzedaż tego dnia idzie poza procedurą).
-- NULL znaczy, że identyfikacja trwa. Rejestracja sprzed migracji ma NULL.
ALTER TABLE oss_rejestracja ADD COLUMN data_zakonczenia TEXT
    CHECK (data_zakonczenia IS NULL OR date(data_zakonczenia) IS data_zakonczenia);

-- Uzupełnienie wstecz z karty tylko tam, gdzie dziennik nie pokazuje zmiany rodzaju tej umowy. Zmiana po
-- zatwierdzeniu listy zostaje w dzienniku, więc jej pozycja zostaje NULL i nie dostaje rodzaju z bieżącej karty.
UPDATE pozycja_listy_plac
   SET rodzaj_umowy = (
       SELECT u.rodzaj FROM umowa_placowa AS u
        WHERE u.id = pozycja_listy_plac.umowa_placowa_id
   )
 WHERE rodzaj_umowy IS NULL
   AND NOT EXISTS (
       SELECT 1 FROM dziennik_zdarzen AS d
        WHERE d.encja = 'umowa_placowa'
          AND d.encja_id = pozycja_listy_plac.umowa_placowa_id
          AND d.operacja = 'umowa_placowa_skorygowana'
          AND json_extract(d.dane_przed, '$.rodzaj') IS NOT json_extract(d.dane_po, '$.rodzaj')
   );

-- Okresy rejestracji w OSS: po zakończeniu identyfikacji podatnik może zarejestrować się ponownie, jako osobny okres
-- z własnymi datami. Dotychczasowy wiersz (`id = 1`) zostaje pierwszym okresem. Tabelę przebudowuję, bo jedyny
-- wiersz wymuszał `id = 1`. Otwarty okres jest co najwyżej jeden: indeks częściowy po państwie, które jest zawsze PL.
ALTER TABLE oss_rejestracja RENAME TO oss_rejestracja_0245;
DROP TRIGGER IF EXISTS trg_oss_rejestracja_entity_id;

CREATE TABLE oss_rejestracja (
    id INTEGER PRIMARY KEY,
    data_rejestracji TEXT NOT NULL CHECK (date(data_rejestracji) IS data_rejestracji),
    data_zakonczenia TEXT CHECK (data_zakonczenia IS NULL OR date(data_zakonczenia) IS data_zakonczenia),
    panstwo_identyfikacji TEXT NOT NULL DEFAULT 'PL' CHECK (panstwo_identyfikacji = 'PL'),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (data_zakonczenia IS NULL OR data_zakonczenia > data_rejestracji)
);

INSERT INTO oss_rejestracja (id, data_rejestracji, data_zakonczenia, panstwo_identyfikacji, entity_id)
SELECT id, data_rejestracji, data_zakonczenia, panstwo_identyfikacji, entity_id FROM oss_rejestracja_0245;

DROP TABLE oss_rejestracja_0245;

CREATE UNIQUE INDEX IF NOT EXISTS oss_rejestracja_jeden_otwarty
    ON oss_rejestracja (panstwo_identyfikacji) WHERE data_zakonczenia IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_oss_rejestracja_entity_id
AFTER INSERT ON oss_rejestracja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE oss_rejestracja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
