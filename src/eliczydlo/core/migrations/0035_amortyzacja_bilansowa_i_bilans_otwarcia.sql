-- Migracja 0035: amortyzacja bilansowa obok podatkowej, odpis
-- wskazujący dekret zamiast wpisu KPiR, dekret bilansu otwarcia.
-- 
--
-- Zakres (wiersz „Amortyzacja
-- bilansowa i kapitały"):
--
--     Druga stawka amortyzacji (bilansowa) obok podatkowej — obie od
-- początku, nawet gdy równe. Odpis wskazujący na dekret
--     zamiast/obok wpisu KPiR (`M/0003_kpir.sql:96` — nowa migracja,
--     kolumna `dekret_id`, obie `NULL`-owalne, `CHECK` na dokładnie
--     jedną wypełnioną). Kapitał zakładowy, zapasowy, wynik roku i lat
--     ubiegłych. Bilans otwarcia jako pierwszy dekret spółki, dopisany
--     do listy czynności właściciela.
--
-- Ta migracja robi trzy rzeczy i każda ma niżej własny akapit
-- uzasadnienia: (A) drugą stawkę amortyzacji, (B) rodzaj dekretu, przez
-- który bilans otwarcia przestaje być obrotem, (C) przebudowę
-- `odpis_amortyzacyjny` tak, żeby odpis wskazywał ALBO wpis KPiR, ALBO
-- dekret ksiąg handlowych.
--
--
-- ==========================================================
-- (A) DRUGA STAWKA AMORTYZACJI — I DLACZEGO JEST NULL-OWALNA
-- ==========================================================
--
-- Decyzja macierzy brzmi: amortyzacja bilansowa równa podatkowej
-- JAKO POLITYKA RACHUNKOWOŚCI, ale „model danych trzyma dwie stawki od
-- pierwszej migracji, nawet gdy niosą tę samą liczbę". Uzasadnienie
-- inżynierskie jest w wypowiedziane wprost i tu się je wykonuje:
-- dołożenie drugiej stawki PO pierwszym odpisie nie jest `ALTER TABLE`,
-- tylko migracją danych z pytaniem „od kiedy ta druga stawka obowiązuje
-- i co z odpisami już zaksięgowanymi", którego w chwili migracji nikt
-- nie będzie umiał odpowiedzieć.
--
-- Kolumna jest NULL-owalna i NIE jest wypełniana kopią stawki
-- podatkowej. To nie jest oszczędność ani odkładanie decyzji — to jest
-- odmowa wpisania podmiotowi polityki rachunkowości, której on nie ma:
--
--   * podmiot na KPiR (jedyny, jakiego dotyczą wszystkie istniejące
--     wiersze tej tabeli) amortyzacji BILANSOWEJ nie prowadzi w ogóle.
--     Wpisanie mu stawki bilansowej równej podatkowej udawałoby wybór,
--     którego nikt nie dokonał, a `srodek_trwaly` jest tabelą, z której
--     czyta się potem JPK_ST — ewidencję składaną do urzędu;
--   * spółka stawkę bilansową PODAJE przy przyjęciu składnika
--     (`ksiegi.amortyzacja.ustal_stawke_bilansowa`) i program jej nie
--     podstawia. Polityka „bilansowa = podatkowa" jest DANĄ wpisywaną
--     przez właściciela raz, a nie wartością domyślną w kodzie —
--     wartość domyślna byłaby polityką rachunkowości ustaloną przez
-- program, czyli dokładnie tym, przed czym przestrzega.
--
-- NULL znaczy tu więc jedno konkretne zdanie: „ten składnik nie ma
-- ustalonej stawki bilansowej". `ksiegi.amortyzacja` odmawia
-- zaksięgowania odpisu takiego składnika i mówi, czego brakuje —
-- tak samo jak generator JPK_ST odmawia przy brakach z migracji 0022.
--
-- Wartość jest `TEXT`-em z `Decimal(str)`, jak `stawka_amortyzacji_
-- roczna` obok — kwoty i stawki w tym programie nie przechodzą przez
-- `REAL`.

ALTER TABLE srodek_trwaly ADD COLUMN stawka_amortyzacji_bilansowa TEXT;


-- ==================================================================
-- (B) RODZAJ DEKRETU — BILANS OTWARCIA NIE JEST OBROTEM OKRESU
-- ==================================================================
--
-- Macierz każe wprowadzić bilans otwarcia „jako pierwszy dekret
-- spółki". Dekret — więc nie osobna tabela sald startowych i nie konto
-- techniczne. To rozstrzygnięcie ma jednak skutek, którego nie widać,
-- dopóki się go nie policzy, i ten skutek jest powodem istnienia tej
-- kolumny.
--
-- `ksiegi.obroty_salda.zestawienie()` rozdziela bilans otwarcia od
-- obrotów GRANICĄ OKRESU: do kolumny „BO" idzie netto ruchów o dacie
-- operacji WCZEŚNIEJSZEJ niż `okres.data_od`, do obrotów cała reszta.
-- Dla drugiego i każdego następnego roku obrotowego to działa i jest
-- poprawne. Dla PIERWSZEGO okresu spółki nie ma czego przenieść: przed
-- jego początkiem nie ma ani jednego zapisu, a dekret otwarcia,
-- datowany dniem rozpoczęcia, wpadłby do OBROTÓW. Zestawienie za
-- pierwszy rok pokazywałoby wtedy kapitał zakładowy jako obrót konta
-- 800 i bilans otwarcia pusty — czyli dwie liczby nieprawdziwe naraz,
-- przy sumach, które nadal się domykają. Błąd cichy, bo Wn = Ma
-- zachodzi w dekrecie otwarcia tak samo jak w każdym innym.
--
-- DLACZEGO NIE KONTO TECHNICZNE (013 / „przeciwstawne konto bilansu
-- otwarcia"). W programach, które wprowadzają salda otwarcia konto po
-- koncie — jednostronnie — konto techniczne jest KONIECZNE, bo bez
-- niego żaden z tych zapisów nie miałby drugiej strony. Tutaj taki
-- zapis w ogóle nie ma jak powstać: `zapis` bez pary odbija się od
-- `trg_dekret_bilans_przy_zatwierdzeniu` (migracja 0033), a
-- `ksiegi.dziennik` nie ma funkcji, która księgowałaby jedną stronę.
-- Bilans otwarcia wchodzi więc JEDNYM dekretem, w którym aktywa stoją
-- po Wn, a pasywa po Ma — i taki dekret jest zbilansowany sam z siebie,
-- bo bilans otwarcia jest bilansem. Konto techniczne byłoby tu kontem,
-- na którym po zaksięgowaniu całości i tak zostaje zero, a które
-- właściciel widzi w planie kont i w zestawieniu do końca życia spółki.
--
-- Zostaje więc oznaczenie samego dekretu. `rodzaj` ma wartość domyślną
-- `'zwykly'` — i to jest jedyne miejsce w tej migracji, w którym
-- wartość domyślna jest na miejscu: nie zgaduje niczego o podmiocie,
-- tylko stwierdza fakt o wierszach już istniejących (żaden z nich nie
-- jest bilansem otwarcia, bo bilansu otwarcia nie było jak wprowadzić).
--
-- STORNO DZIEDZICZY RODZAJ (`ksiegi.dziennik.stornuj_czerwonym`).
-- Storno bilansu otwarcia z rodzajem `'zwykly'` zdejmowałoby z obrotów
-- kwotę, której w obrotach nigdy nie było, a zostawiało ją w kolumnie
-- BO — czyli jedna korekta rozbijałaby obie kolumny naraz.
--
-- Indeks pilnuje JEDNEGO czynnego bilansu otwarcia na okres. Dwa
-- bilanse otwarcia to nie jest „bilans otwarcia w dwóch ratach" —
-- to jest kapitał zakładowy zaksięgowany dwa razy. Storno i dekret
-- storna są z indeksu wyłączone, żeby po korekcie dało się wprowadzić
-- bilans otwarcia jeszcze raz; to ta sama zasada, co przy
-- `dekretacja.dekret_dokumentu`.

ALTER TABLE dekret ADD COLUMN rodzaj TEXT NOT NULL DEFAULT 'zwykly'
    CHECK (rodzaj IN ('zwykly', 'bilans_otwarcia'));

CREATE UNIQUE INDEX IF NOT EXISTS idx_dekret_jeden_bilans_otwarcia_na_okres
    ON dekret (okres_id)
 WHERE rodzaj = 'bilans_otwarcia'
   AND status <> 'stornowany'
   AND storno_do_dekretu_id IS NULL;


-- =========================================================
-- (C) ODPIS WSKAZUJE WPIS KPiR ALBO DEKRET — DOKŁADNIE JEDEN
-- =========================================================
--
-- `odpis_amortyzacyjny.kpir_wpis_id` (migracja 0003) wiąże odpis z
-- księgą przychodów i rozchodów. Spółka takiej księgi nie prowadzi;
-- jej odpis jest dekretem (Wn 400 „Amortyzacja", Ma 070 „Umorzenie
-- środków trwałych"). Dochodzi więc `dekret_id`, a `CHECK` pilnuje, że
-- wypełniona jest DOKŁADNIE JEDNA z dwóch kolumn.
--
-- Dokładnie jedna, a nie „co najmniej jedna":
--
--   * ZERO wypełnionych to odpis, który zdjął wartość ze składnika, a
--     nie trafił do żadnej księgi. Ewidencja środków trwałych i księga
--     rozjeżdżają się wtedy o kwotę odpisu i nie ma czego z czym
--     porównać — a `odpis_amortyzacyjny` jest jedynym miejscem, z
--     którego liczy się wartość netto składnika;
--   * OBIE wypełnione to ten sam odpis zaksięgowany dwa razy, w dwóch
--     ewidencjach naraz. Podmiot prowadzi ALBO KPiR, ALBO księgi
--     rachunkowe — jednocześnie nie prowadzi obu, więc wiersz z obiema
--     kolumnami opisuje sytuację, która nie istnieje.
--
-- `CHECK` obejmujący dwie kolumny jest ograniczeniem TABELI, a takiego
-- SQLite nie umie dołożyć przez `ALTER TABLE` — stąd przebudowa, tym
-- samym wzorcem, co przebudowa `dokument` w migracji 0026. BEZ
-- `PRAGMA foreign_keys = OFF`: wyłączenie więzów w środku migracji
-- zostaje na całym połączeniu, gdyby cokolwiek dalej padło, a
-- `core/db.py` włącza je świadomie przy każdym otwarciu. Tabela nie ma
-- samowskazań ani żadnego wiersza, który by na nią wskazywał, więc
-- procedura sprowadza się do przepisania wierszy.
--
-- Wiersze istniejące przechodzą bez zmiany treści: wszystkie mają
-- `kpir_wpis_id` wypełnione, bo `kpir.srodki_trwale.zaksieguj_odpis`
-- wstawia odpis i wpis KPiR w jednej transakcji i nigdy nie zostawia
-- tam NULL-a. Gdyby jednak w bazie siedział odpis bez wpisu — wstawiony
-- ręcznym SQL-em — `CHECK` odmówi PRZEPISANIA takiego wiersza i cała
-- migracja padnie. To jest zachowanie zamierzone: odpis bez księgi jest
-- rozjazdem ewidencji z księgą, a migracja, która go po cichu przepisze,
-- utrwali różnicę zamiast ją pokazać.
--
-- `UNIQUE (srodek_trwaly_id, miesiac)` zostaje bez zmian. Jeden
-- składnik ma w danym miesiącu jeden odpis — także po dołożeniu
-- amortyzacji bilansowej, bo podmiot prowadzi jedną z dwóch ewidencji,
-- nie obie. Kwota w kolumnie `kwota` jest kwotą ZAKSIĘGOWANĄ: dla
-- podmiotu na KPiR podatkową, dla spółki bilansową. Różnica między
-- ratą bilansową a podatkową spółki jest materiałem dla ewidencji
-- różnic przy CIT i policzy się ją z dwóch stawek —
-- trzecia kolumna kwotowa trzymałaby tu liczbę wyprowadzalną, czyli
-- drugie źródło prawdy, które rozjedzie się przy pierwszej korekcie.

ALTER TABLE odpis_amortyzacyjny RENAME TO _odpis_amortyzacyjny_0035_stare;

CREATE TABLE odpis_amortyzacyjny (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
    miesiac TEXT NOT NULL,              -- 'YYYY-MM'
    kwota TEXT NOT NULL,

    -- Odpis podmiotu na KPiR. Wskazuje wpis kol. 15.
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),

    -- Odpis podmiotu na księgach rachunkowych. Wskazuje dekret
    -- Wn 400 / Ma 070 (albo 075 dla WNiP).
    dekret_id INTEGER REFERENCES dekret (id),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    -- Znacznik podmiotu wraz z wyzwalaczem odtworzone jeden do jednego
    -- z migracji 0016 — razem ze starą tabelą znikł także wyzwalacz.
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (srodek_trwaly_id, miesiac),

    -- Dokładnie jedna z dwóch — uzasadnienie w nagłówku sekcji (C).
    CHECK ((kpir_wpis_id IS NULL) <> (dekret_id IS NULL))
);

INSERT INTO odpis_amortyzacyjny (
    id, srodek_trwaly_id, miesiac, kwota, kpir_wpis_id, dekret_id,
    utworzono_ts, entity_id
)
SELECT
    id, srodek_trwaly_id, miesiac, kwota, kpir_wpis_id, NULL,
    utworzono_ts, entity_id
  FROM _odpis_amortyzacyjny_0035_stare;

DROP TABLE _odpis_amortyzacyjny_0035_stare;

CREATE TRIGGER IF NOT EXISTS trg_odpis_amortyzacyjny_entity_id
AFTER INSERT ON odpis_amortyzacyjny
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE odpis_amortyzacyjny
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Odczyt „które odpisy tego składnika już są w księdze" chodzi po
-- `srodek_trwaly_id` (`plan_odpisow`, `plan_amortyzacji`) — `UNIQUE`
-- wyżej obsługuje go swoim indeksem, więc osobnego nie ma. Dochodzi
-- indeks po `dekret_id`, bo storno odpisu pyta w drugą stronę: „który
-- odpis księgował ten dekret".
CREATE INDEX IF NOT EXISTS idx_odpis_amortyzacyjny_dekret
    ON odpis_amortyzacyjny (dekret_id) WHERE dekret_id IS NOT NULL;
