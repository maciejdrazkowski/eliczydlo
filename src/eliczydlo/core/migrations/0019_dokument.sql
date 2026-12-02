-- Migracja 0019: minimalny agregat dokumentu.
--
-- Do tej pory „dokument" istniał w programie wyłącznie jako kolumna w
-- tabeli tego, co z niego zaksięgowano: faktura zakupu miała ścieżkę
-- XML-a, faktura sprzedaży swoją, wyciąg bankowy swoją. Nie było
-- miejsca, w którym da się zapytać „czy ten papier już u mnie jest",
-- bo pytanie przechodziło przez trzy różne tabele o trzech różnych
-- kształtach.
--
-- To nie jest porządkowanie dla porządku. Ta sama faktura kosztowa
-- potrafi przyjść dwiema drogami naraz: PDF-em na maila od kontrahenta i
-- XML-em z KSeF. Zaksięgowana dwa razy zawyża koszty i zaniża podatek —
-- czyli jest błędem w tę stronę, którą kontrola znajduje.
--
-- Wykrywanie duplikatu ma tu TRZY siły sygnału, nie jedną:
--
--   1. `hash_sha256` — te same bajty. Rozstrzyga twardo (UNIQUE):
--      ponowne wczytanie tego samego pliku nie zakłada nowego wiersza.
--   2. `nr_ksef` — ten sam numer KSeF. Też twardo (UNIQUE), bo numer
--      nadaje Ministerstwo i jest niepowtarzalny z definicji.
--   3. numer dokumentu + NIP kontrahenta — MIĘKKO, tylko indeks do
--      wyszukania. PDF i XML tej samej faktury mają inne bajty i tylko
--      jeden z nich ma numer KSeF, więc twarda reguła odrzucałaby
--      dokumenty, które trzeba przyjąć (np. skan załącznika). Program ma
--      tu ostrzec człowieka, a nie decydować za niego.
--
-- Wersjonowanie jest dopisywaniem, nie nadpisywaniem: korekta to NOWY
-- wiersz z `poprzednia_wersja_id` wskazującym na poprzedni. Dokument
-- księgowy przechowuje się pięć lat i pytanie „co dokładnie miałem w
-- ręku, kiedy księgowałem" musi mieć odpowiedź także po korekcie.
-- Wersja bieżąca to ta, na którą nikt nie wskazuje.
--
-- `hash_sha256` trzyma skrót w TEJ SAMEJ POSTACI, w jakiej podaje go
-- KSeF: base64 z surowego SHA-256, nie zapis szesnastkowy. Wybór nie
-- jest kosmetyczny — faktura pobrana z KSeF i ten sam plik wczytany
-- ręcznie muszą dać identyczny napis, inaczej kolumna wygląda na
-- porównywalną, a po cichu nie jest.
--
-- Kolumna jest opcjonalna, bo są wiersze bez skrótu: SQL nie policzy go
-- z pliku na dysku przy zasiewie, a KSeF nie zawsze przysyła nagłówek
-- z hashem. Nowe rejestracje idą przez `uslugi.dokumenty`, gdzie skrót
-- liczy się z bajtów i jest wymagany.

CREATE TABLE IF NOT EXISTS dokument (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'faktura_sprzedazy', 'faktura_zakupu', 'wyciag_bankowy', 'upo', 'inny'
    )),
    -- Numer nadany przez wystawcę ('FV/2026/7', 'FZ/123/08/2026').
    numer_dokumentu TEXT,
    nr_ksef TEXT,
    kontrahent_nip TEXT,
    data_dokumentu TEXT,                    -- 'YYYY-MM-DD'
    kwota_brutto TEXT,                      -- tekstowo, jak wszędzie w tym programie
    hash_sha256 TEXT,
    rozmiar_bajtow INTEGER,
    sciezka TEXT NOT NULL,
    zrodlo TEXT NOT NULL CHECK (zrodlo IN (
        'ksef', 'wystawienie', 'recznie', 'import'
    )),
    wersja INTEGER NOT NULL DEFAULT 1,
    poprzednia_wersja_id INTEGER REFERENCES dokument (id),
    -- Na co ten dokument został zaksięgowany. Puste znaczy: leży, nie
    -- jest zaksięgowany — i to jest stan, o którym program ma umieć
    -- powiedzieć, a nie stan, którego nie widzi.
    encja_typ TEXT CHECK (encja_typ IN (
        'faktura_sprzedazy', 'faktura_zakupu', 'wyciag_bankowy'
    )),
    encja_id INTEGER,
    dodano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_dokument_hash
    ON dokument (hash_sha256) WHERE hash_sha256 IS NOT NULL;

-- Numer KSeF pilnowany jest przy REJESTRACJI (`uslugi.dokumenty` odmawia
-- przyjęcia dokumentu o numerze, który już jest), ale indeks jest zwykły,
-- nie UNIQUE — i to jest decyzja, nie przeoczenie.
--
-- Numer KSeF trafia na fakturę SPRZEDAŻY trzema drogami (`faktury/wystaw`,
-- `ksef/dosylka`, `ksef/rozstrzygnij`), zawsze wewnątrz tej samej
-- transakcji, która zapisuje fakt udanej wysyłki. Naruszenie ograniczenia
-- w tym miejscu wywróciłoby transakcję i wycofało zapis o wysyłce, która
-- NAPRAWDĘ się odbyła — czyli baza zapomniałaby o fakturze przyjętej już
-- przez Ministerstwo. Twarde ograniczenie ochroniłoby przed powtórzonym
-- numerem, którego KSeF z definicji nie nadaje, kosztem rozjazdu z
-- rzeczywistością w jedynym momencie, gdy to naprawdę boli.
--
-- Idempotencję pobierania trzyma i tak `faktura_zakupu.nr_ksef UNIQUE`
-- (migracja 0002).
CREATE INDEX IF NOT EXISTS idx_dokument_nr_ksef
    ON dokument (nr_ksef);

-- Miękki sygnał duplikatu: ten sam numer od tego samego kontrahenta.
CREATE INDEX IF NOT EXISTS idx_dokument_numer_kontrahent
    ON dokument (kontrahent_nip, numer_dokumentu);

CREATE INDEX IF NOT EXISTS idx_dokument_encja
    ON dokument (encja_typ, encja_id);

CREATE INDEX IF NOT EXISTS idx_dokument_wersja
    ON dokument (poprzednia_wersja_id);

-- Zasianie z tego, co już jest w bazie. Bez tego agregat startuje pusty
-- i pierwsza pobrana faktura wyglądałaby na pierwszy dokument w firmie —
-- a wykrywanie duplikatów nie działałoby dla niczego sprzed dzisiaj.
INSERT INTO dokument (
    rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
    kwota_brutto, hash_sha256, sciezka, zrodlo, encja_typ, encja_id
)
SELECT
    'faktura_zakupu', z.numer_faktury, z.nr_ksef, z.sprzedawca_nip,
    z.data_wystawienia, CAST(z.brutto AS TEXT),
    -- Skrót przenoszony TYLKO wtedy, gdy w źródle jest niepowtarzalny.
    -- Dwie faktury o tym samym hashu w `faktura_zakupu` są same w sobie
    -- podejrzane, ale nie mogą wywrócić migracji na indeksie UNIQUE —
    -- wchodzą bez skrótu i zostają do obejrzenia przez człowieka.
    CASE WHEN (
        SELECT count(*) FROM faktura_zakupu AS z2
         WHERE z2.hash_sha256_ksef = z.hash_sha256_ksef
    ) = 1 THEN z.hash_sha256_ksef END,
    z.sciezka_xml, 'ksef', 'faktura_zakupu', z.id
FROM faktura_zakupu AS z
WHERE NOT EXISTS (
    SELECT 1 FROM dokument AS d
     WHERE d.encja_typ = 'faktura_zakupu' AND d.encja_id = z.id
);

INSERT INTO dokument (
    rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
    kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
)
SELECT
    'faktura_sprzedazy', s.numer, s.nr_ksef, s.nabywca_nip,
    s.data_wystawienia, s.brutto, s.sciezka_xml, 'wystawienie',
    'faktura_sprzedazy', s.id
FROM faktura_sprzedazy AS s
WHERE s.sciezka_xml IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM dokument AS d
     WHERE d.encja_typ = 'faktura_sprzedazy' AND d.encja_id = s.id
);

-- Znacznik podmiotu jak w migracji 0016.
CREATE TRIGGER IF NOT EXISTS trg_dokument_entity_id
AFTER INSERT ON dokument
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dokument
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
