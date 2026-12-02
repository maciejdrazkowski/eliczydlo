-- Migracja 0033: fundament ksiąg handlowych — okres obrotowy, plan kont,
-- dziennik księgowań (dekret) i zapis dwustronny.
--
-- Do tej migracji program nie znał ani jednego pojęcia ksiąg
-- rachunkowych (grep: zero trafień). Ta migracja zakłada CZTERY tabele
-- i nic poza nimi — nie rusza `kpir_wpis`, `srodek_trwaly` ani niczego,
-- co należy do toru KPiR osoby fizycznej.
--
--
-- DLACZEGO WSZYSTKIE BAZY, A NIE TYLKO BAZA SPÓŁKI
--
-- Migracje w tym programie stosują się BEZWARUNKOWO. Cena jest widoczna
-- i przyjęta: baza jednoosobowej działalności dostanie cztery puste
-- tabele ksiąg, tak jak baza spółki dostanie pustą `kpir_wpis`. Cena
-- rozwiązania przeciwnego byłaby niewidoczna i wyższa —
-- `schema_migrations` przestałaby jednoznacznie odpowiadać na pytanie
-- „jaka to wersja bazy", a na tej odpowiedzi stoi odtworzenie z kopii
-- zapasowej i sprawdzenie zgodności przy starcie
-- (`core/db.py:326` `zapewnij_baze_nie_wyprzedzila_programu`). Pusta
-- tabela nie kłamie; kłamie dopiero ekran, który ją pokaże — i to jest
-- problem nawigacji GUI, rozwiązywany tam, gdzie widać jego skutek.
--
--
-- DLACZEGO KWOTA ZAPISU JEST `INTEGER` W GROSZACH, A NIE `TEXT`
--
-- W całej reszcie tego programu kwoty leżą jako `TEXT` i wracają przez
-- `Decimal(str)` — i tak ma zostać wszędzie tam, gdzie kwotę czyta
-- wyłącznie Python. Tabela `zapis` jest jedynym miejscem, w którym
-- kwotę musi zsumować SAM SQLITE: niezmienniczość Wn = Ma ma być
-- pilnowana także wtedy, gdy ktoś dopisze wiersz ręcznym SQL-em z
-- pominięciem kodu aplikacji (zasada 1 migracji 0026: blokada w
-- schemacie przed blokadą w kodzie).
--
-- Na `TEXT` tej sumy NIE DA SIĘ policzyć dokładnie. `SUM(CAST(kwota AS
-- REAL))` liczy w liczbach zmiennoprzecinkowych, w których 10,10 + 2,24
-- nie jest równe 12,34 — wyzwalacz odmawiałby zatwierdzenia dekretów
-- POPRAWNYCH, i to nieregularnie, zależnie od kwot. Wyzwalacz, który
-- czasem kłamie, jest gorszy od braku wyzwalacza, bo uczy obchodzenia
-- go. `INTEGER` w groszach sumuje się w SQLite dokładnie i w obie
-- strony (Python: `Decimal(grosze) / 100`, bez zaokrąglania — patrz
-- `eliczydlo/ksiegi/model.py`).
--
-- To jest odstępstwo od stylu sąsiadów WYŁĄCZNIE w tej jednej kolumnie
-- i wyłącznie z tego powodu. Kwoty, których SQL nie sumuje, zostają
-- tekstem tak jak dotąd.
--
--
-- CZEGO TA MIGRACJA CELOWO NIE ROBI
--
--   * Nie dodaje kolumny amortyzacji bilansowej do `srodek_trwaly`.
-- Decyzja należy do późniejszej zmiany i to
--     ona zakłada model odpisu wskazującego na dekret; dołożenie tu
--     samej kolumny bez odbiorcy zestarzałoby się przed nią.
-- * Nie zakłada tabeli polityki rachunkowości ani mapowania
-- kont na pozycje sprawozdania. Jedno i drugie należy do
--     zmiany sprawozdawczej — tu byłyby tabelami bez czytelnika.
--   * Nie zapisuje w schemacie ŻADNEGO słownika znaczników JPK_KR_PD.
--     Kolumna `konto.znacznik_jpk_kr` jest wolnym tekstem i NULL-owalna
-- słownik jest przepisem, a przepisy w tym programie
--     mieszkają w rejestrze reguł z datą obowiązywania, nie w `CHECK`,
--     który trzeba by zmieniać migracją przy każdej nowelizacji.
-- * Nie zakłada zespołu 5 w seedzie planu kont — ale też
--     go nie ZABRANIA. Schemat dopuszcza zespoły 0–8; to, czego w
--     seedzie nie ma, właściciel dopisuje w pliku, nie w migracji.


-- =====================================================================
-- 1. OKRES OBROTOWY — para dat, nie liczba
-- =====================================================================
--
-- Rok obrotowy jest tu PARĄ DAT, a nie rokiem jako liczbą, i nic w
-- programie nie zakłada dwunastu miesięcy. Powód jest konkretny:
-- pierwszy okres spółki rozpoczętej w drugiej połowie roku
-- kalendarzowego wolno połączyć z rokiem następnym, czyli może być
-- DŁUŻSZY niż rok. Przy `rok INTEGER` ta sytuacja kosztuje migrację
-- danych; przy parze dat nie kosztuje nic.
--
-- `nazwa` jest etykietą dla człowieka ('2027', '14.07.2026–31.12.2027'),
-- nie kluczem semantycznym — dlatego jest `TEXT` i unikalna, a wszystkie
-- pytania „do którego okresu należy ta data" odpowiada para dat.
CREATE TABLE IF NOT EXISTS okres_obrotowy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    nazwa TEXT NOT NULL,
    data_od TEXT NOT NULL,                  -- 'YYYY-MM-DD'
    data_do TEXT NOT NULL,                  -- 'YYYY-MM-DD', WŁĄCZNIE

    status TEXT NOT NULL DEFAULT 'otwarty'
        CHECK (status IN ('otwarty', 'zamkniety')),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (nazwa),
    CHECK (data_do >= data_od)
);

-- Dwa okresy obrotowe obowiązujące tego samego dnia znaczą dwa różne
-- bilanse za ten sam dzień. Wzorzec wprost z `trg_profil_podatkowy_
-- nakladanie_*` (migracja 0026) — z tą różnicą, że tutaj obie daty są
-- `NOT NULL`, więc `COALESCE` nie jest potrzebny: okres bez końca nie
-- istnieje.
CREATE TRIGGER IF NOT EXISTS trg_okres_obrotowy_nakladanie_insert
BEFORE INSERT ON okres_obrotowy
WHEN EXISTS (
    SELECT 1 FROM okres_obrotowy AS o
     WHERE NEW.data_od <= o.data_do
       AND NEW.data_do >= o.data_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okres obrotowy nachodzi na istniejący okres. Dwa okresy obowiązujące tego samego dnia znaczą dwa różne bilanse za ten sam dzień — domknij poprzedni okres wcześniejszą datą końca albo zacznij nowy po niej.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_obrotowy_nakladanie_update
BEFORE UPDATE OF data_od, data_do ON okres_obrotowy
WHEN EXISTS (
    SELECT 1 FROM okres_obrotowy AS o
     WHERE o.id <> NEW.id
       AND NEW.data_od <= o.data_do
       AND NEW.data_do >= o.data_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniony okres obrotowy nachodzi na inny okres. Domknij sąsiedni okres, zanim rozszerzysz ten.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_obrotowy_entity_id
AFTER INSERT ON okres_obrotowy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE okres_obrotowy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 2. KONTO — plan kont
-- =====================================================================
--
-- Analityka jest KROPKĄ PO NUMERZE SYNTETYCZNYM ('201.1122003017'), nie
-- osobną tabelą poziomów. Powód: klucz analityki rozrachunków to i tak
-- NIP, którym kluczowany jest `kontrahenci_cache` (migracja 0010) —
-- osobna tabela poziomów byłaby drugą ewidencją tego samego klucza.
--
-- `numer_nadrzedny` jest kluczem obcym na `konto (numer)`, więc konto
-- analityczne NIE MOŻE wskazać nieistniejącego syntetycznego (SQLite ma
-- `PRAGMA foreign_keys = ON`, `core/db.py:107`). Osobny wyzwalacz niżej
-- pilnuje drugiej połowy tej samej reguły: konta z kropką bez wskazania
-- nadrzędnego.
--
-- `zespol` jest przepisany z pierwszej cyfry numeru i związany z nią
-- `CHECK`-iem — kolumna istnieje po to, żeby dało się pytać o zespół
-- indeksem, a `CHECK` po to, żeby nie dało się jej rozjechać z numerem.
--
-- `obowiazuje_do IS NULL` znaczy OBOWIĄZUJE NADAL (zasada 3 migracji
-- 0026), a nie „nie ten okres". Konto z zapisami nie znika — dostaje
-- datę zamknięcia; usunięcia broni wyzwalacz niżej.
CREATE TABLE IF NOT EXISTS konto (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    numer TEXT NOT NULL,
    nazwa TEXT NOT NULL,
    zespol INTEGER NOT NULL CHECK (zespol BETWEEN 0 AND 8),

    rodzaj TEXT NOT NULL
        CHECK (rodzaj IN ('bilansowe', 'wynikowe', 'pozabilansowe')),
    -- 'dwustronne' to konto, które w zależności od stanu rozrachunku ma
    -- saldo po obu stronach (rozrachunki z kontrahentami) — nie jest to
    -- „nie wiadomo", tylko odrębna, prawdziwa własność konta.
    typ_salda TEXT NOT NULL
        CHECK (typ_salda IN ('Wn', 'Ma', 'dwustronne')),

    numer_nadrzedny TEXT REFERENCES konto (numer),

    -- Decyzja kolumna od pierwszej migracji, wypełniana leniwie.
    -- NULL znaczy „znacznik jeszcze nieprzypisany" i jest stanem
    -- DOPUSZCZALNYM — odmowa ma paść dopiero przy próbie wygenerowania
    -- JPK_KR_PD, nie przy zakładaniu konta, bo wtedy blokowałaby pracę
    -- na rzecz obowiązku, który jeszcze nie nadszedł.
    znacznik_jpk_kr TEXT,

    obowiazuje_od TEXT NOT NULL,            -- 'YYYY-MM-DD'
    obowiazuje_do TEXT,                     -- NULL = obowiązuje nadal

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (numer),
    CHECK (zespol = CAST(SUBSTR(numer, 1, 1) AS INTEGER)),
    CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od)
);

CREATE INDEX IF NOT EXISTS idx_konto_zespol ON konto (zespol);
CREATE INDEX IF NOT EXISTS idx_konto_nadrzedne ON konto (numer_nadrzedny);

-- Konto analityczne bez wskazanego konta nadrzędnego. Klucz obcy łapie
-- wskazanie NIEISTNIEJĄCE, ale nie łapie wskazania POMINIĘTEGO — a
-- analityka wisząca w powietrzu psuje każde zestawienie syntetyczne,
-- bo jej kwoty nie doliczą się do żadnego konta nadrzędnego.
CREATE TRIGGER IF NOT EXISTS trg_konto_analityka_ma_nadrzedne
BEFORE INSERT ON konto
WHEN INSTR(NEW.numer, '.') > 0 AND NEW.numer_nadrzedny IS NULL
BEGIN
    SELECT RAISE(ABORT,
        'Konto analityczne (numer z kropką) musi wskazywać istniejące konto nadrzędne. Bez tego wskazania jego kwoty nie doliczą się do żadnego konta syntetycznego i zestawienie obrotów i sald przestanie się zgadzać.');
END;

-- Konto, na którym są zapisy, NIE ZNIKA. Skasowanie go zostawiłoby
-- zapisy wskazujące w pustkę (klucz obcy odmówi) albo — po ręcznym
-- wyłączeniu kluczy obcych — księgę, w której nie da się odczytać, co
-- właściwie zaksięgowano. Konto wychodzące z użycia dostaje
-- `obowiazuje_do`, i to jest cała procedura.
CREATE TRIGGER IF NOT EXISTS trg_konto_z_zapisami_nie_znika
BEFORE DELETE ON konto
WHEN EXISTS (SELECT 1 FROM zapis WHERE konto_numer = OLD.numer)
BEGIN
    SELECT RAISE(ABORT,
        'Na tym koncie są zapisy — konta z zapisami nie wolno usunąć. Konto wychodzące z użycia zamyka się datą (`obowiazuje_do`); księga musi zostać czytelna także po latach.');
END;

CREATE TRIGGER IF NOT EXISTS trg_konto_entity_id
AFTER INSERT ON konto
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE konto
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 3. DEKRET — nagłówek dowodu księgowego (dziennik księgowań)
-- =====================================================================
--
-- `status` ma trzy wartości i każda znaczy co innego dla trwałości:
--   * 'roboczy'      — wolno dopisywać, poprawiać i kasować zapisy;
--   * 'zatwierdzony' — zamknięty na zawsze, poprawka wyłącznie stornem;
--   * 'stornowany'   — zatwierdzony dekret, do którego powstało storno.
--
-- Przejście 'roboczy' -> 'zatwierdzony' jest tym momentem, w którym
-- sprawdzana jest niezmienniczość Wn = Ma (wyzwalacz niżej). Dekret
-- roboczy WOLNO mieć niezbilansowany — właśnie po to jest roboczy.
CREATE TABLE IF NOT EXISTS dekret (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    okres_id INTEGER NOT NULL REFERENCES okres_obrotowy (id),
    numer INTEGER NOT NULL,

    data_operacji TEXT NOT NULL,            -- 'YYYY-MM-DD'
    data_zaksiegowania TEXT NOT NULL,       -- 'YYYY-MM-DD'

    -- Dowód źródłowy. NULL znaczy: dekret bez dokumentu w kartotece
    -- (polecenie księgowania, storno) — stan prawdziwy i częsty, nie
    -- brak danych.
    dokument_id INTEGER REFERENCES dokument (id),

    opis TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'roboczy'
        CHECK (status IN ('roboczy', 'zatwierdzony', 'stornowany')),

    -- Wypełnione wyłącznie w dekrecie BĘDĄCYM stornem; wskazuje dekret
    -- stornowany. Decyzja — storno czerwone, patrz komentarz przy
    -- `zapis.kwota_grosze`.
    storno_do_dekretu_id INTEGER REFERENCES dekret (id),

    zatwierdzono_ts TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (okres_id, numer),
    CHECK (data_zaksiegowania >= data_operacji),
    CHECK (status = 'roboczy' OR zatwierdzono_ts IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_dekret_okres ON dekret (okres_id);
CREATE INDEX IF NOT EXISTS idx_dekret_storno ON dekret (storno_do_dekretu_id);


-- =====================================================================
-- 4. ZAPIS — pozycja dekretu, jedna strona jednego konta
-- =====================================================================
--
-- KWOTA UJEMNA JEST DOPUSZCZALNA I TO JEST DECYZJA, NIE PRZEOCZENIE.
--
-- Storno w tym programie jest CZERWONE: korekta to kwota
-- ujemna po TEJ SAMEJ stronie, nie zapis odwrotny po stronie
-- przeciwnej. Storno czarne nie wymagałoby kwot ujemnych — i właśnie ta
-- prostota jest pułapką: zapis odwrotny PODBIJA OBROTY obu kont o kwotę
-- korekty, więc zestawienie obrotów i sald po kilku poprawkach pokazuje
-- obroty, których nigdy nie było. A zestawienie obrotów i sald jest w
-- tym programie jedyną kontrolą, na której stoi odbiór całego toru.
--
-- Konsekwencja, którą trzeba tu zapisać, żeby nikt jej później nie
-- „naprawił": `CHECK (kwota_grosze > 0)` W TEJ TABELI BYŁBY BŁĘDEM.
-- Niezmienniczość Wn = Ma sprawdza się na sumach ZE ZNAKIEM, nie na
-- sumach wartości bezwzględnych — patrz wyzwalacz zatwierdzenia niżej.
-- Zabroniona jest wyłącznie kwota ZEROWA: zapis na zero nie jest
-- korektą ani operacją, jest wierszem bez treści.
CREATE TABLE IF NOT EXISTS zapis (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    dekret_id INTEGER NOT NULL REFERENCES dekret (id),
    lp INTEGER NOT NULL,

    konto_numer TEXT NOT NULL REFERENCES konto (numer),
    strona TEXT NOT NULL CHECK (strona IN ('Wn', 'Ma')),

    -- W GROSZACH, ze znakiem. Uzasadnienie typu — w nagłówku pliku.
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze <> 0),

    opis TEXT,

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (dekret_id, lp)
);

CREATE INDEX IF NOT EXISTS idx_zapis_dekret ON zapis (dekret_id);
CREATE INDEX IF NOT EXISTS idx_zapis_konto ON zapis (konto_numer);

CREATE TRIGGER IF NOT EXISTS trg_dekret_entity_id
AFTER INSERT ON dekret
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dekret
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zapis_entity_id
AFTER INSERT ON zapis
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zapis
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 5. NIEZMIENNICZOŚĆ Wn = Ma — poziom SCHEMATU
-- =====================================================================
--
-- To jest pierwszy z DWÓCH niezależnych poziomów tej samej reguły.
-- Drugim jest kod (`eliczydlo/ksiegi/dziennik.py`), który liczy obie
-- strony w `Decimal` i odmawia, zanim cokolwiek dotknie bazy. Oba są
-- potrzebne osobno i żaden nie jest kopią drugiego:
--
--   * kod odmawia z komunikatem dla człowieka i nie zostawia śladu po
--     próbie, ale nie widzi ręcznego SQL-a ani kodu dopisanego za rok;
--   * wyzwalacz widzi każdą drogę do bazy, ale mówi jednym zdaniem i
--     nie wie, ile brakuje.
--
-- Suma liczona jest ZE ZNAKIEM (`Wn` na plus, `Ma` na minus), bo storno
-- czerwone wpisuje kwoty ujemne po tej samej stronie — suma wartości
-- bezwzględnych przepuściłaby dekret, w którym storno stoi po złej
-- stronie.
CREATE TRIGGER IF NOT EXISTS trg_dekret_bilans_przy_zatwierdzeniu
BEFORE UPDATE OF status ON dekret
WHEN NEW.status = 'zatwierdzony'
 AND OLD.status <> 'zatwierdzony'
 AND (
    SELECT COALESCE(SUM(
        CASE strona WHEN 'Wn' THEN kwota_grosze ELSE -kwota_grosze END
    ), 0)
      FROM zapis
     WHERE dekret_id = NEW.id
 ) <> 0
BEGIN
    SELECT RAISE(ABORT,
        'Dekret jest niezbilansowany — suma Wn nie równa się sumie Ma. Zapis dwustronny bez tej równości nie jest księgowaniem, tylko notatką: nie da się z niego zbudować ani bilansu, ani zestawienia obrotów i sald. Popraw kwoty w dekrecie roboczym i zatwierdź go ponownie.');
END;

-- Dekret bez ani jednego zapisu sumuje się do zera i przeszedłby przez
-- wyzwalacz wyżej. Zatwierdzony pusty dekret zajmuje numer w dzienniku
-- i nie da się go już ani wypełnić, ani skasować — dlatego odmowa jest
-- osobna i ma własny komunikat.
CREATE TRIGGER IF NOT EXISTS trg_dekret_pusty_nie_do_zatwierdzenia
BEFORE UPDATE OF status ON dekret
WHEN NEW.status = 'zatwierdzony'
 AND OLD.status <> 'zatwierdzony'
 AND NOT EXISTS (SELECT 1 FROM zapis WHERE dekret_id = NEW.id)
BEGIN
    SELECT RAISE(ABORT,
        'Dekret nie ma ani jednego zapisu — nie ma czego zatwierdzać. Zatwierdzony pusty dekret zająłby numer w dzienniku bez treści i nie dałoby się go już ani wypełnić, ani usunąć.');
END;


-- =====================================================================
-- 6. NIEZMIENNOŚĆ ZATWIERDZONEGO ZAPISU
-- =====================================================================
--
-- [WIEDZA] Ustawa o rachunkowości wymaga, żeby zapisu w księgach nie
-- dało się zmienić po zatwierdzeniu — korektę robi się stornem. Program
-- zna już ten wzorzec z KPiR (faktura trafiająca w zamknięty miesiąc).
--
-- Jedyne przejście dopuszczone po zatwierdzeniu to
-- 'zatwierdzony' -> 'stornowany', i wyłącznie ono: wyzwalacz porównuje
-- KAŻDĄ pozostałą kolumnę nagłówka i odmawia, jeżeli zmieniła się przy
-- okazji. Zmiana daty albo opisu zatwierdzonego dekretu „przy okazji
-- stornowania" jest dokładnie tą cichą korektą, której zakaz ma bronić.
CREATE TRIGGER IF NOT EXISTS trg_dekret_zatwierdzony_niezmienny
BEFORE UPDATE ON dekret
WHEN OLD.status IN ('zatwierdzony', 'stornowany')
 AND NOT (
        NEW.status = 'stornowany'
    AND OLD.status = 'zatwierdzony'
    AND NEW.okres_id = OLD.okres_id
    AND NEW.numer = OLD.numer
    AND NEW.data_operacji = OLD.data_operacji
    AND NEW.data_zaksiegowania = OLD.data_zaksiegowania
    AND NEW.opis = OLD.opis
    AND IFNULL(NEW.dokument_id, -1) = IFNULL(OLD.dokument_id, -1)
    AND IFNULL(NEW.storno_do_dekretu_id, -1) = IFNULL(OLD.storno_do_dekretu_id, -1)
    AND IFNULL(NEW.zatwierdzono_ts, '') = IFNULL(OLD.zatwierdzono_ts, '')
 )
BEGIN
    SELECT RAISE(ABORT,
        'Zatwierdzonego dekretu nie wolno zmienić. Jedyna dopuszczalna zmiana to oznaczenie go jako stornowanego, i to bez ruszania pozostałych pól. Poprawkę treści wprowadza się osobnym dekretem storna, żeby księga pokazywała, co było zaksięgowane pierwotnie i czym to poprawiono.');
END;

CREATE TRIGGER IF NOT EXISTS trg_dekret_zatwierdzony_nie_do_usuniecia
BEFORE DELETE ON dekret
WHEN OLD.status IN ('zatwierdzony', 'stornowany')
BEGIN
    SELECT RAISE(ABORT,
        'Zatwierdzonego dekretu nie wolno usunąć — dziennik księgowań jest ciągły i luka w numeracji jest brakiem dowodu, a nie porządkiem. Błędny dekret poprawia się stornem.');
END;

CREATE TRIGGER IF NOT EXISTS trg_zapis_tylko_do_dekretu_roboczego
BEFORE INSERT ON zapis
WHEN (SELECT status FROM dekret WHERE id = NEW.dekret_id) <> 'roboczy'
BEGIN
    SELECT RAISE(ABORT,
        'Do zatwierdzonego dekretu nie wolno dopisać zapisu. Zapis dodany po zatwierdzeniu rozbiłby równość Wn = Ma, którą zatwierdzenie właśnie potwierdziło.');
END;

CREATE TRIGGER IF NOT EXISTS trg_zapis_zatwierdzony_niezmienny
BEFORE UPDATE ON zapis
WHEN (SELECT status FROM dekret WHERE id = OLD.dekret_id) <> 'roboczy'
BEGIN
    SELECT RAISE(ABORT,
        'Zapisu w zatwierdzonym dekrecie nie wolno zmienić. Korektę wprowadza się stornem czerwonym — kwotą ujemną po tej samej stronie, osobnym dekretem.');
END;

CREATE TRIGGER IF NOT EXISTS trg_zapis_zatwierdzony_nie_do_usuniecia
BEFORE DELETE ON zapis
WHEN (SELECT status FROM dekret WHERE id = OLD.dekret_id) <> 'roboczy'
BEGIN
    SELECT RAISE(ABORT,
        'Zapisu z zatwierdzonego dekretu nie wolno usunąć. Korektę wprowadza się stornem czerwonym — kwotą ujemną po tej samej stronie, osobnym dekretem.');
END;
