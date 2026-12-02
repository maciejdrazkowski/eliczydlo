-- Migracja 0047: `dokument.encja_typ` zna wpłatę i umowę.
--
-- Kopie z `uslugi.dokumenty.zarejestruj_kopie` (potwierdzenie przelewu
-- przy `podatki wplata dodaj --plik`, skan umowy przy `umowy dodaj
-- --plik`) wchodziły do rejestru z `encja_typ IS NULL`, więc
-- `dokumenty.model.niezaksiegowane` pokazywał je jako dokumenty leżące
-- bez księgowania — choć każdy z nich jest przypięty do wiersza `wplata`
-- albo `umowa`. CHECK z migracji 0026 znał tylko cztery typy encji, więc
-- powiązania nie dało się zapisać. Od tej migracji wiązanie robi
-- `zapisz_wplate`/`dodaj_umowe` w tej samej transakcji co kopia.
--
-- Zmiana CHECK w SQLite wymaga przebudowy tabeli. Procedura jak w 0009
-- (dokumentacja SQLite, „Making Other Kinds Of Table Schema Changes”):
-- `foreign_keys` OFF na czas przebudowy, bo `wplata`, `umowa`,
-- `rozstrzygniecie_duplikatu`, `dekret` i inne mają FOREIGN KEY na
-- `dokument (id)`. Nowa tabela powstaje pod nazwą tymczasową, stara
-- znika, nowa przejmuje nazwę — klucze obce innych tabel wskazują po
-- nazwie, a `id` się nie zmieniają, więc po podmianie są poprawne.
-- Inaczej niż w 0026 (`RENAME` starej): przy włączonym przepisywaniu
-- odwołań `RENAME` starej tabeli przestawiłby klucze obce pięciu tabel na
-- nazwę, która zaraz zniknie.
--
-- Kolumny, indeksy i wyzwalacz jeden do jednego z 0026; jedyna zmiana to
-- dwie wartości w CHECK `encja_typ`.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE _dokument_0047_nowy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'faktura_sprzedazy', 'faktura_zakupu', 'wyciag_bankowy', 'upo', 'inny'
    )),
    numer_dokumentu TEXT,
    nr_ksef TEXT,
    kontrahent_nip TEXT,
    data_dokumentu TEXT,
    kwota_brutto TEXT,
    hash_sha256 TEXT,
    rozmiar_bajtow INTEGER,
    sciezka TEXT NOT NULL,
    zrodlo TEXT NOT NULL CHECK (zrodlo IN (
        'ksef', 'wystawienie', 'recznie', 'import'
    )),
    wersja INTEGER NOT NULL DEFAULT 1,
    poprzednia_wersja_id INTEGER REFERENCES dokument (id),
    -- Jedyna zmiana wobec 0026: dochodzą 'wplata' i 'umowa'.
    encja_typ TEXT CHECK (encja_typ IN (
        'faktura_sprzedazy', 'faktura_zakupu', 'wyciag_bankowy', 'srodek_trwaly',
        'wplata', 'umowa'
    )),
    encja_id INTEGER,
    dodano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO _dokument_0047_nowy (
    id, rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
    kwota_brutto, hash_sha256, rozmiar_bajtow, sciezka, zrodlo, wersja,
    poprzednia_wersja_id, encja_typ, encja_id, dodano_ts, entity_id
)
SELECT
    id, rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
    kwota_brutto, hash_sha256, rozmiar_bajtow, sciezka, zrodlo, wersja,
    poprzednia_wersja_id, encja_typ, encja_id, dodano_ts, entity_id
  FROM dokument;

-- Licznik AUTOINCREMENT. `DROP TABLE dokument` kasuje wpis `dokument` w
-- `sqlite_sequence`, a nowa tabela ma po INSERT licznik równy najwyższemu
-- istniejącemu `id`. Gdyby właściciel usunął kiedyś dokument o największym
-- `id`, to `id` wróciłoby do obiegu, a dziennik zdarzeń i ścieżki kopii
-- wskazują dokumenty po `id`. Licznik starej tabeli przechodzi więc na
-- nową: UPDATE, gdy INSERT założył już wiersz licznika, INSERT, gdy
-- nowa tabela jest pusta (wiersza nie ma), i nic, gdy stara tabela nigdy
-- nie dostała wiersza.
UPDATE sqlite_sequence
   SET seq = max(seq, coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'dokument'), 0))
 WHERE name = '_dokument_0047_nowy';

INSERT INTO sqlite_sequence (name, seq)
SELECT '_dokument_0047_nowy', seq
  FROM sqlite_sequence
 WHERE name = 'dokument'
   AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = '_dokument_0047_nowy');

DROP TABLE dokument;

ALTER TABLE _dokument_0047_nowy RENAME TO dokument;

CREATE UNIQUE INDEX IF NOT EXISTS idx_dokument_hash
    ON dokument (hash_sha256) WHERE hash_sha256 IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_dokument_nr_ksef
    ON dokument (nr_ksef);

CREATE INDEX IF NOT EXISTS idx_dokument_numer_kontrahent
    ON dokument (kontrahent_nip, numer_dokumentu);

CREATE INDEX IF NOT EXISTS idx_dokument_encja
    ON dokument (encja_typ, encja_id);

CREATE INDEX IF NOT EXISTS idx_dokument_wersja
    ON dokument (poprzednia_wersja_id);

CREATE TRIGGER IF NOT EXISTS trg_dokument_entity_id
AFTER INSERT ON dokument
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dokument
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Kopie przyjęte przed tą migracją: powiązanie tylko tam, gdzie jest
-- jednoznaczne — dokument bez encji, wskazany przez dokładnie jeden
-- wiersz jednej tabeli. Dokument wskazany przez dwa wiersze (rejestr
-- dokumentów do tej pory na to nie pozwalał, bo kopia tego samego pliku
-- to odmowa duplikatu) zostaje bez encji i widać go jako leżący — program
-- nie wybiera za właściciela.
UPDATE dokument
   SET encja_typ = 'wplata',
       encja_id = (SELECT w.id FROM wplata AS w WHERE w.dokument_id = dokument.id)
 WHERE encja_typ IS NULL
   AND (SELECT count(*) FROM wplata AS w WHERE w.dokument_id = dokument.id) = 1
   AND NOT EXISTS (SELECT 1 FROM umowa AS u WHERE u.dokument_id = dokument.id);

UPDATE dokument
   SET encja_typ = 'umowa',
       encja_id = (SELECT u.id FROM umowa AS u WHERE u.dokument_id = dokument.id)
 WHERE encja_typ IS NULL
   AND (SELECT count(*) FROM umowa AS u WHERE u.dokument_id = dokument.id) = 1
   AND NOT EXISTS (SELECT 1 FROM wplata AS w WHERE w.dokument_id = dokument.id);

-- Kontrola kluczy obcych PRZED zatwierdzeniem. `PRAGMA foreign_key_check`
-- po COMMIT zwracałby wiersze do `executescript`, który je odrzuca, więc
-- naruszenie przeszłoby bez śladu. Tymczasowa tabela z nazwanym CHECK
-- zamienia je w błąd: jeśli po przebudowie klucz obcy wskazuje
-- nieistniejący wiersz, INSERT odmawia, `executescript` rzuca
-- `IntegrityError`, a `db.migruj` cofa transakcję i przywraca
-- `foreign_keys`. Migracja nie zostaje wtedy zapisana w
-- `schema_migrations`, a tabela `dokument` zostaje taka, jaka była.
-- Kontrola obejmuje tylko tabele z kluczem obcym na `dokument` (i sam
-- `dokument` z `poprzednia_wersja_id`): `foreign_key_check` bez argumentu
-- sprawdza całą bazę, więc osierocony wiersz w niezwiązanej tabeli
-- blokowałby tę migrację. Filtr `parent = 'dokument'` zostawia poza kontrolą
-- sieroty w innych kluczach tych samych tabel (np. `dekret.storno_do_dekretu_id`):
-- ta migracja ich nie dotyka. Nazwa CHECK mówi, gdzie szukać reszty.
CREATE TEMP TABLE _kontrola_0047 (
    ok INTEGER NOT NULL
        CONSTRAINT klucz_obcy_wskazuje_nieistniejacy_wiersz_uruchom_PRAGMA_foreign_key_check
        CHECK (ok = 1)
);

INSERT INTO _kontrola_0047 (ok)
SELECT 0 WHERE EXISTS (SELECT 1 FROM pragma_foreign_key_check('dokument') WHERE "parent" = 'dokument')
            OR EXISTS (SELECT 1 FROM pragma_foreign_key_check('wplata') WHERE "parent" = 'dokument')
            OR EXISTS (SELECT 1 FROM pragma_foreign_key_check('umowa') WHERE "parent" = 'dokument')
            OR EXISTS (SELECT 1 FROM pragma_foreign_key_check('dekret') WHERE "parent" = 'dokument')
            OR EXISTS (SELECT 1 FROM pragma_foreign_key_check('rozstrzygniecie_duplikatu') WHERE "parent" = 'dokument');

DROP TABLE _kontrola_0047;

COMMIT;

PRAGMA foreign_keys = ON;
