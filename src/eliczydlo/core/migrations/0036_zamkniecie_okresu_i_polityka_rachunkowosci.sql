-- Migracja 0036: pieczęć zamknięcia okresu obrotowego, twardość
-- zamknięcia i polityka rachunkowości jako wersjonowany wiersz.
-- 
-- plus dosypka decyzji przypisanej w macierzy do.
--
-- Zakres (wiersz „Zamknięcie okresu i
-- roku, bilans + RZiS"):
--
--     `ksiegi/zamkniecie.py` — pieczęć okresu zestawieniem obrotów i
--     sald plus wersją reguł (wzorzec: `kpir/zamkniecie.py:79-104`,
--     **kopiowany jako wzorzec, nie importowany**). Przeksięgowanie
--     wyniku na koniec roku. Mapowanie konto → pozycja sprawozdania
--     jako dane. Bilans i RZiS z kontrolą aktywa = pasywa. Wydruk do
--     `20_BIEZACE/`.
--
-- Zakres stosowanych uproszczeń:
--
--     Rekomendacja: pakiet uproszczeń jednostki małej, zapisany JAWNIE
--     w jednym miejscu jako wersjonowana „polityka rachunkowości" z
--     datą obowiązywania — nie rozsiany po kodzie jako domyślne
--     zachowania. […] Struktura do powtórzenia istnieje w repo i jest
--     dobra — `profil_podatkowy` (`M/0026:392-426`) trzyma decyzję
--     podatnika jako wiersz z okresem obowiązywania i bez wartości
--     domyślnej […]. Polityka rachunkowości ma być drugą taką tabelą.
--
-- Migracja robi trzy rzeczy: (A) politykę rachunkowości, (B) pieczęć
-- zamknięcia okresu, (C) twardość zamknięcia — wyzwalacze, o które
-- odbija się każda droga do bazy, nie tylko warstwa usług.


-- ==========================================================
-- (A) POLITYKA RACHUNKOWOŚCI — WERSJONOWANA DATĄ, BEZ DOMYŚLNYCH
-- ==========================================================
--
-- Wzorzec skopiowany z `profil_podatkowy` (migracja 0026), łącznie z
-- jego trzema mechanizmami: `date(x) IS x` na kolumnach dat, NULL w
-- `obowiazuje_do` jako „obowiązuje nadal" i para wyzwalaczy nakładania
-- z `COALESCE(..., '9999-12-31')`. Powód powtórzenia, a nie
-- uogólnienia w jedną tabelę „ustawień z datą": profil podatkowy i
-- polityka rachunkowości mają różne kolumny, różne `CHECK`-i i różnych
-- czytelników; wspólna tabela klucz-wartość odebrałaby obu więzy, które
-- są tu połową wartości.
--
-- ŻADNEJ WARTOŚCI DOMYŚLNEJ i to jest sedno nie oszczędność:
-- każde uproszczenie jednostki małej jest ŚWIADOMĄ REZYGNACJĄ Z
-- INFORMACJI, a różnica między programem księgowym a programem, który
-- udaje księgowego, polega dokładnie na tym, czy tę rezygnację widać.
-- `DEFAULT 'pominiety'` przy odroczonym podatku byłby polityką
-- rachunkowości ustaloną przez program za jednostkę — czyli tym, przed
-- czym przestrzega wprost.
--
-- UCHWAŁA JEST KOLUMNĄ, NIE KOMENTARZEM. Cytat z „stosowanie
-- uproszczeń dla jednostki mikro albo małej wymaga **uchwały organu
-- zatwierdzającego** — to jest dokument spółki, nie ustawienie w pliku
-- konfiguracyjnym; program ma tę uchwałę odnotować (data, treść,
-- zakres uproszczeń) i odmówić generowania sprawozdania w wariancie,
-- którego uchwały nie ma, zamiast wybierać wariant domyślnie". Dlatego
-- `uchwala_data` i `uchwala_oznaczenie` są `NOT NULL`: polityka bez
-- uchwały nie jest polityką w trakcie wprowadzania, jest polityką
-- wymyśloną przez program.

CREATE TABLE IF NOT EXISTS polityka_rachunkowosci (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- `date(x) IS x` przepuszcza wyłącznie poprawną datę ISO. `IS`, a
    -- NIE `=`: dla napisu, który datą nie jest, `date(x)` zwraca NULL,
    -- a `NULL = x` daje NULL — warunek NIEPOTWIERDZONY, który CHECK w
    -- SQLite przepuszcza jak spełniony. Uzasadnienie w całości przy
    -- `profil_podatkowy.obowiazuje_od` (migracja 0026).
    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = OBOWIĄZUJE NADAL. Każde porównanie z tą kolumną MUSI iść
    -- przez `COALESCE(obowiazuje_do, '9999-12-31')` — tak, jak robią to
    -- wyzwalacze nakładania niżej.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    -- Uchwała organu zatwierdzającego. `oznaczenie` jest napisem
    -- dla człowieka („Uchwała nr 1/2027 Zgromadzenia Wspólników") —
    -- program go nie parsuje i nie ma prawa, bo numeracja uchwał jest
    -- sprawą spółki.
    uchwala_data TEXT NOT NULL CHECK (date(uchwala_data) IS uchwala_data),
    uchwala_oznaczenie TEXT NOT NULL CHECK (trim(uchwala_oznaczenie) <> ''),

    -- załącznik sprawozdania. '5' = jednostka mała (rekomendacja),
    -- '4' = mikro, '1' = pełny. Napisy, nie liczby: to są NUMERY
    -- załączników do ustawy o rachunkowości, a nie wielkości, które da
    -- się porównać ani zsumować.
    zalacznik_sprawozdania TEXT NOT NULL
        CHECK (zalacznik_sprawozdania IN ('1', '4', '5')),

    -- wariant rachunku zysków i strat.
    wariant_rzis TEXT NOT NULL
        CHECK (wariant_rzis IN ('porownawczy', 'kalkulacyjny')),

    -- (a): odroczony podatek dochodowy.
    odroczony_podatek TEXT NOT NULL
        CHECK (odroczony_podatek IN ('ustalany', 'pominiety')),

    -- (b): amortyzacja bilansowa równa podatkowej. Wartość
    -- 'rowna_podatkowej' NIE zwalnia z wpisania stawki bilansowej przy
    -- składniku — `srodek_trwaly.stawka_amortyzacji_bilansowa`
    -- (migracja 0035) zostaje `NULL`-owalna i nadal wymaga podania.
    -- Polityka mówi, jaką liczbę wpisać; nie wpisuje jej za nikogo.
    amortyzacja_bilansowa TEXT NOT NULL
        CHECK (amortyzacja_bilansowa IN ('rowna_podatkowej', 'wlasna')),

    -- (c): próg istotności, poniżej którego nie tworzy się rozliczeń
    -- międzyokresowych. `TEXT` z `Decimal(str)` — kwoty w tym programie
    -- nie przechodzą przez `REAL`.
    prog_istotnosci_rmk TEXT NOT NULL CHECK (trim(prog_istotnosci_rmk) <> ''),

    -- (d): klasyfikacja leasingu.
    leasing TEXT NOT NULL CHECK (leasing IN ('podatkowy', 'bilansowy')),

    -- (e): rachunek przepływów pieniężnych i zestawienie zmian w
    -- kapitale.
    rachunek_przeplywow TEXT NOT NULL
        CHECK (rachunek_przeplywow IN ('sporzadzany', 'pominiety')),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Dwie polityki nie mogą zaczynać się tego samego dnia — nie dałoby się
-- rozstrzygnąć, która obowiązuje.
CREATE UNIQUE INDEX IF NOT EXISTS uq_polityka_rachunkowosci_od
    ON polityka_rachunkowosci (obowiazuje_od);

-- NAJWYŻEJ JEDNA POLITYKA OTWARTA. Wyrażenie `(obowiazuje_do IS NULL)`
-- w kluczu daje dla każdego indeksowanego wiersza stałą 1, więc drugi
-- taki wiersz odbija się o unikalność. Zwykłe `UNIQUE (obowiazuje_do)`
-- byłoby GORSZE NIŻ NIC: dwa NULL-e w UNIQUE w SQLite nie kolidują.
CREATE UNIQUE INDEX IF NOT EXISTS uq_polityka_rachunkowosci_otwarta
    ON polityka_rachunkowosci ((obowiazuje_do IS NULL))
    WHERE obowiazuje_do IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_polityka_rachunkowosci_nakladanie_insert
BEFORE INSERT ON polityka_rachunkowosci
WHEN EXISTS (
    SELECT 1 FROM polityka_rachunkowosci AS p
     WHERE NEW.obowiazuje_od <= COALESCE(p.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= p.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okres polityki rachunkowości nachodzi na istniejącą politykę. Domknij poprzednią datą zakończenia, zanim zapiszesz nową — dwie polityki obowiązujące tego samego dnia znaczą dwa różne sprawozdania za ten sam rok.');
END;

CREATE TRIGGER IF NOT EXISTS trg_polityka_rachunkowosci_nakladanie_update
BEFORE UPDATE OF obowiazuje_od, obowiazuje_do ON polityka_rachunkowosci
WHEN EXISTS (
    SELECT 1 FROM polityka_rachunkowosci AS p
     WHERE p.id <> NEW.id
       AND NEW.obowiazuje_od <= COALESCE(p.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= p.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniony okres polityki rachunkowości nachodzi na inną politykę. Domknij sąsiedni okres, zanim rozszerzysz ten.');
END;

CREATE TRIGGER IF NOT EXISTS trg_polityka_rachunkowosci_entity_id
AFTER INSERT ON polityka_rachunkowosci
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE polityka_rachunkowosci
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- ==========================================================
-- (B) PIECZĘĆ ZAMKNIĘCIA OKRESU
-- ==========================================================
--
-- Wzorzec z `kpir/zamkniecie.py:79-104` i `kpir/zamkniecie_roku.py`
-- SKOPIOWANY, nie zaimportowany — tak każe macierz i tak każe kierunek
-- zależności: `ksiegi` nie wolno zależeć od `kpir`. Pieczęć niesie
-- dokładnie trzy odpowiedzi na pytanie „czym to było policzone":
--
--   * `suma_kontrolna` — skrót z zestawienia obrotów i sald okresu, bo
--     to zestawienie JEST treścią zamknięcia ksiąg. Skrót z samych
--     dekretów byłby skrótem z wejścia, a pieczętuje się wynik;
--   * `wersja_regul` — stempel `podatki.rejestr_regul.wersja_regul` na
--     ostatni dzień okresu. Poprawka kwoty przepisowej wprowadzona do
--     programu później zmienia wynik dla tego samego okresu i bez tego
--     zapisu nie zostawia po sobie żadnego śladu;
--   * `polityka_id` — którą polityką rachunkowości liczono. To jest ta
--     sama myśl co `wersja_regul`, tylko po stronie decyzji jednostki,
--     a nie przepisu: bilans policzony przy uproszczeniach jednostki
--     małej i bilans policzony bez nich to dwa różne dokumenty i
--     różnicy nie widać po samych liczbach.
--
-- `dekret_wyniku_id` NULL-owalny i to jest stan PRAWDZIWY, nie brak
-- danych: okres, w którym nie było ani jednego obrotu na koncie
-- wynikowym, nie ma czego przeksięgować, a dekret na zero jest wierszem
-- bez treści (`zapis.kwota_grosze <> 0`, migracja 0033).
--
-- ID okresu, nie rok: rok obrotowy w tym programie jest PARĄ DAT
-- bo pierwszy okres
-- spółki wolno połączyć z rokiem następnym. Pieczęć kluczowana rokiem
-- nie umiałaby zapieczętować takiego okresu ani razu.

CREATE TABLE IF NOT EXISTS zamkniecie_okresu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    okres_id INTEGER NOT NULL UNIQUE REFERENCES okres_obrotowy (id),

    suma_kontrolna TEXT NOT NULL CHECK (trim(suma_kontrolna) <> ''),
    wersja_regul TEXT NOT NULL CHECK (trim(wersja_regul) <> ''),
    polityka_id INTEGER NOT NULL REFERENCES polityka_rachunkowosci (id),

    -- Dekret przeksięgowania wyniku na konto 860. NULL = okres bez
    -- jednego obrotu wynikowego, patrz wyżej.
    dekret_wyniku_id INTEGER REFERENCES dekret (id),

    -- Wynik finansowy okresu jako `TEXT` z `Decimal(str)`, dodatni =
    -- zysk. Zapisany OBOK skrótu wyłącznie jako czytelny kontekst dla
    -- człowieka — mechanizmem wykrywania zmian jest `suma_kontrolna`,
    -- nie ta liczba.
    wynik_finansowy TEXT NOT NULL,

    zamknieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_zamkniecie_okresu_entity_id
AFTER INSERT ON zamkniecie_okresu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zamkniecie_okresu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- ==========================================================
-- (C) TWARDOŚĆ ZAMKNIĘCIA
-- ==========================================================
--
-- `model.wymagaj_okres_otwarty` odmawia księgowania w zamkniętym
-- okresie już od migracji 0033 — ale odmawia w PYTHONIE, na jednej
-- ścieżce, i nie widzi ani ręcznego SQL-a, ani kodu dopisanego za rok.
-- Zamknięcie okresu obrotowego jest oświadczeniem, że ksiąg tego roku
-- już się nie zmienia; oświadczenie pilnowane wyłącznie przez wołającego
-- jest obietnicą, nie więzem. Stąd wyzwalacze niżej — ta sama zasada,
-- co przy `trg_dekret_zatwierdzony_niezmienny` (migracja 0033), tylko o
-- piętro wyżej: tam niezmienny jest pojedynczy dekret, tu cały okres.
--
-- Kolejność wewnątrz `ksiegi.zamkniecie.zamknij_okres` jest przez to
-- WYMUSZONA i to jest zaleta, nie kłopot: dekret przeksięgowania wyniku
-- musi powstać ZANIM okres dostanie status `zamkniety`, bo po tej
-- chwili nie powstanie już żaden. Zamiana kolejności nie da się
-- „przeoczyć" — odbije się od wyzwalacza w tej samej transakcji.

CREATE TRIGGER IF NOT EXISTS trg_dekret_nie_w_zamknietym_okresie_insert
BEFORE INSERT ON dekret
WHEN EXISTS (
    SELECT 1 FROM okres_obrotowy AS o
     WHERE o.id = NEW.okres_id AND o.status = 'zamkniety'
)
BEGIN
    SELECT RAISE(ABORT,
        'Okres obrotowy jest zamknięty — nie powstanie w nim żaden nowy dekret, także storno. Dokument dotyczący zamkniętego roku księguje się w okresie bieżącym.');
END;

CREATE TRIGGER IF NOT EXISTS trg_dekret_nie_w_zamknietym_okresie_update
BEFORE UPDATE ON dekret
WHEN EXISTS (
    SELECT 1 FROM okres_obrotowy AS o
     WHERE o.id = OLD.okres_id AND o.status = 'zamkniety'
)
BEGIN
    SELECT RAISE(ABORT,
        'Dekret należy do zamkniętego okresu obrotowego i nie da się go zmienić — ani statusu, ani daty, ani opisu. Zamknięcie okresu jest oświadczeniem, że ksiąg tego roku już się nie zmienia.');
END;

CREATE TRIGGER IF NOT EXISTS trg_dekret_nie_w_zamknietym_okresie_delete
BEFORE DELETE ON dekret
WHEN EXISTS (
    SELECT 1 FROM okres_obrotowy AS o
     WHERE o.id = OLD.okres_id AND o.status = 'zamkniety'
)
BEGIN
    SELECT RAISE(ABORT,
        'Dekret należy do zamkniętego okresu obrotowego i nie da się go usunąć.');
END;

-- Zapis osobno od dekretu: `trg_zapis_tylko_do_dekretu_roboczego`
-- (migracja 0033) broni już wstawiania zapisu do dekretu
-- zatwierdzonego, ale dekret ROBOCZY w zamkniętym okresie jest stanem
-- możliwym (powstał przed zamknięciem i nie został zatwierdzony) — a
-- dopisanie mu zapisu po zamknięciu zmieniałoby treść zamkniętego roku
-- bez dotykania tabeli `dekret`.
CREATE TRIGGER IF NOT EXISTS trg_zapis_nie_w_zamknietym_okresie_insert
BEFORE INSERT ON zapis
WHEN EXISTS (
    SELECT 1 FROM dekret AS d
     JOIN okres_obrotowy AS o ON o.id = d.okres_id
     WHERE d.id = NEW.dekret_id AND o.status = 'zamkniety'
)
BEGIN
    SELECT RAISE(ABORT,
        'Zapis należałby do dekretu z zamkniętego okresu obrotowego. Ksiąg zamkniętego roku nie uzupełnia się — operacja, o której wiadomo później, jest operacją okresu bieżącego.');
END;

CREATE TRIGGER IF NOT EXISTS trg_zapis_nie_w_zamknietym_okresie_update
BEFORE UPDATE ON zapis
WHEN EXISTS (
    SELECT 1 FROM dekret AS d
     JOIN okres_obrotowy AS o ON o.id = d.okres_id
     WHERE d.id = OLD.dekret_id AND o.status = 'zamkniety'
)
BEGIN
    SELECT RAISE(ABORT,
        'Zapis należy do zamkniętego okresu obrotowego i nie da się go zmienić.');
END;

CREATE TRIGGER IF NOT EXISTS trg_zapis_nie_w_zamknietym_okresie_delete
BEFORE DELETE ON zapis
WHEN EXISTS (
    SELECT 1 FROM dekret AS d
     JOIN okres_obrotowy AS o ON o.id = d.okres_id
     WHERE d.id = OLD.dekret_id AND o.status = 'zamkniety'
)
BEGIN
    SELECT RAISE(ABORT,
        'Zapis należy do zamkniętego okresu obrotowego i nie da się go usunąć.');
END;

-- OKRES ZAMKNIĘTY SIĘ NIE OTWIERA. Gdyby się otwierał, wszystkie
-- wyzwalacze wyżej byłyby opcją do wyłączenia jedną instrukcją UPDATE —
-- czyli nie byłyby więzem. Korekta roku, o której wiadomo po
-- zamknięciu, jest operacją okresu bieżącego i tak ją ujmuje ustawa;
-- ponowne otwarcie ksiąg nie jest czynnością księgową, tylko
-- zacieraniem śladu.
CREATE TRIGGER IF NOT EXISTS trg_okres_zamkniety_nie_wraca
BEFORE UPDATE OF status ON okres_obrotowy
WHEN OLD.status = 'zamkniety' AND NEW.status <> 'zamkniety'
BEGIN
    SELECT RAISE(ABORT,
        'Zamkniętego okresu obrotowego nie otwiera się z powrotem. Poprawka, o której wiadomo po zamknięciu roku, jest operacją okresu bieżącego — ponowne otwarcie ksiąg zacierałoby ślad po tym, co zostało zamknięte.');
END;

-- Granice zamkniętego okresu też nie. Bez tego zamknięcie dałoby się
-- obejść przesunięciem daty końca — dekret wpadłby wtedy do okresu
-- następnego, a pieczęć opisywałaby księgę o innych granicach niż ta,
-- którą pieczętowała.
CREATE TRIGGER IF NOT EXISTS trg_okres_zamkniety_bez_zmiany_granic
BEFORE UPDATE OF data_od, data_do ON okres_obrotowy
WHEN OLD.status = 'zamkniety'
  AND (NEW.data_od <> OLD.data_od OR NEW.data_do <> OLD.data_do)
BEGIN
    SELECT RAISE(ABORT,
        'Okres obrotowy jest zamknięty — jego granic nie da się przesunąć. Pieczęć zamknięcia opisuje księgę o tych właśnie datach.');
END;

-- Sama pieczęć jest niezmienna i nieusuwalna. Pieczęć, którą wolno
-- nadpisać, nie jest pieczęcią.
--
-- `UPDATE OF <kolumny>`, a nie `UPDATE` w całości, i to nie jest
-- osłabienie więzu: wymienione są WSZYSTKIE kolumny treści pieczęci, a
-- poza listą zostaje jedynie `entity_id` — stemplowany przez sam
-- schemat wyzwalaczem `trg_zamkniecie_okresu_entity_id` tuż po wstawieniu
-- wiersza. Wyzwalacz bez listy kolumn odbijałby własny stempel podmiotu
-- (w tej bazie `PRAGMA recursive_triggers` jest włączona) i pieczęć nie
-- dałaby się zapisać ANI RAZU. Znacznik podmiotu nie jest treścią
-- pieczęci: mówi, czyja to baza, nie co zostało zamknięte.
CREATE TRIGGER IF NOT EXISTS trg_zamkniecie_okresu_niezmienne
BEFORE UPDATE OF okres_id, suma_kontrolna, wersja_regul, polityka_id,
                 dekret_wyniku_id, wynik_finansowy, zamknieto_ts
ON zamkniecie_okresu
BEGIN
    SELECT RAISE(ABORT,
        'Pieczęć zamknięcia okresu jest niezmienna — opisuje stan ksiąg z chwili zamknięcia i nadpisana przestałaby cokolwiek dowodzić.');
END;

CREATE TRIGGER IF NOT EXISTS trg_zamkniecie_okresu_nieusuwalne
BEFORE DELETE ON zamkniecie_okresu
BEGIN
    SELECT RAISE(ABORT,
        'Pieczęci zamknięcia okresu nie da się usunąć.');
END;
