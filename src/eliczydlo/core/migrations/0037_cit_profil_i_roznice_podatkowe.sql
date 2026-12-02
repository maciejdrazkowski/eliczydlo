-- Migracja 0037: podatek dochodowy od osób prawnych — kartoteka
-- podatkowa spółki, ewidencja różnic między wynikiem rachunkowym a
-- podatkowym i wpłata zaliczki CIT.
-- 
--
-- Zakres (wiersz „CIT: dochód
-- podatkowy, zaliczki, dane do CIT-8 `[...]"):
--
--     `podatki/cit.py` — dochód podatkowy z wyniku bilansowego przez
--     ewidencję różnic; zaliczki; ewidencja faktycznych wpłat
--     (rozszerzenie `podatki/wplaty.py` o rodzaj „zaliczka CIT" —
--     obowiązuje tak samo: pusty
--     rejestr znaczy „nie zapłacono"); stawki jako nowe klucze
--     `podatki/rejestr_regul.py`. Rozszerzenie `CHECK` na
--     `forma_opodatkowania` (`M/0026:425-426`) albo osobna kartoteka
--     podatkowa spółki — do rozstrzygnięcia w paczce, nie tutaj.
--
-- Za decyzją ratyfikowaną: CIT KLASYCZNY, stawka 9% dla małego
-- podatnika; estońskiego (ryczałtu od dochodów spółek) nie budujemy.
--
-- Migracja robi trzy rzeczy: (A) kartotekę podatkową spółki — czyli
-- ROZSTRZYGNIĘCIE punktu odłożonego przez macierz, (B) ewidencję
-- różnic, (C) rozszerzenie `wplata.rodzaj` o zaliczkę CIT.


-- ==========================================================
-- (A) KARTOTEKA PODATKOWA SPÓŁKI — OSOBNA TABELA, NIE SZERSZY `CHECK`
-- ==========================================================
--
-- Macierz zostawiła wybór paczce: rozszerzyć `CHECK` na
-- `profil_podatkowy.forma_opodatkowania` (dopuścić czwartą wartość
-- 'cit') albo założyć osobną kartotekę. Rozstrzygnięcie: OSOBNA
-- TABELA, i to nie z ostrożności, tylko z pomiaru kolumn.
--
-- `profil_podatkowy` (migracja 0026) trzyma obok formy opodatkowania
-- `status_vat` i `kod_urzedu_skarbowego`, a jego czytelnicy
-- (`podatki/profil.py`, `podatki/deklaracja.py`, `podatki/
-- skladka_roczna.py`) pytają go o rzeczy, które istnieją WYŁĄCZNIE u
-- osoby fizycznej: stawkę PIT, ulgę na start, podstawę składki
-- zdrowotnej przedsiębiorcy. Czwarta wartość 'cit' w tamtym `CHECK`
-- oznaczałaby, że każda z tych funkcji musi od tej pory pytać „a czy to
-- przypadkiem nie spółka" — czyli `if spółka` w module PIT-owym,
-- dokładnie to, czego zakazuje decyzja (rozgałęzienie po formie
-- prawnej mieszka w warstwie usług i w nawigacji, nigdy w module
-- domenowym).
--
-- Odwrotnie też nie działa: spółka potrzebuje dwóch pól, których osoba
-- fizyczna nie ma wcale — statusu małego podatnika i częstotliwości
-- zaliczek. Doklejone do `profil_podatkowy` byłyby kolumnami NULL w
-- każdym wierszu jednoosobowej działalności, czyli więzem, którego nie
-- da się postawić.
--
-- Wspólny zostaje MECHANIZM, nie tabela: daty obowiązywania, NULL jako
-- „obowiązuje nadal", para wyzwalaczy nakładania z
-- `COALESCE(..., '9999-12-31')`, brak wartości domyślnych. Ten sam
-- wzorzec powtórzyła już `polityka_rachunkowosci` (migracja 0036) i z
-- tego samego powodu.

CREATE TABLE IF NOT EXISTS profil_cit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- `date(x) IS x`, nie `=`: dla napisu, który datą nie jest,
    -- `date(x)` zwraca NULL, a `NULL = x` daje NULL — warunek
    -- NIEPOTWIERDZONY, który CHECK przepuszcza jak spełniony.
    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = OBOWIĄZUJE NADAL. To jest przeciwieństwo „okres się nie
    -- zaczął" — każde porównanie MUSI iść przez
    -- `COALESCE(obowiazuje_do, '9999-12-31')`.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    -- BEZ WARTOŚCI DOMYŚLNEJ. `DEFAULT 'maly'` byłoby stwierdzeniem, że
    -- spółka mieści się w limicie przychodu — a to jest fakt o
    -- przychodzie roku POPRZEDNIEGO, którego program nie zna (pierwszy
    -- rok spółki nie ma poprzednika, a lata dalsze mogą limit przekroczyć
    -- w połowie roku bez śladu w tej bazie). Status wpisuje człowiek,
    -- który sprawdził liczbę, i podaje w `podstawa`, skąd ją ma.
    --
    -- Trzy wartości, nie dwie, mimo że stawka wychodzi ta sama dla
    -- dwóch pierwszych. `[WIEDZA]` Stawkę 9% stosuje mały podatnik ORAZ
    -- podatnik rozpoczynający działalność w roku jej rozpoczęcia — to
    -- są dwa RÓŻNE tytuły z dwoma różnymi warunkami i sklejenie ich w
    -- jedną wartość odebrałoby kontroli odpowiedź na pytanie, na jakiej
    -- podstawie spółka liczyła 9% w danym roku.
    status_podatnika TEXT NOT NULL
        CHECK (status_podatnika IN ('maly', 'rozpoczynajacy', 'pozostaly')),

    -- Też bez domyślnej. `[WIEDZA]` Zaliczki kwartalne są UPRAWNIENIEM
    -- części podatników, nie stanem zastanym; wybrane przez program za
    -- spółkę oznaczałyby zaliczki płacone rzadziej, niż wolno.
    czestotliwosc_zaliczek TEXT NOT NULL
        CHECK (czestotliwosc_zaliczek IN ('miesieczna', 'kwartalna')),

    -- Skąd wiadomo, że status jest taki. Kolumna NOT NULL i niepusta z
    -- tego samego powodu, dla którego `Regula` w rejestrze reguł nosi
    -- `zrodlo`: wpis bez źródła jest cudzą pamięcią, nie ustaleniem.
    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Najwyżej jedna kartoteka otwarta. Bez tego indeksu dwa wiersze bez
-- daty końca obowiązywałyby naraz i pytanie „jaka stawka w tym dniu"
-- miałoby dwie odpowiedzi.
CREATE UNIQUE INDEX IF NOT EXISTS uq_profil_cit_otwarty
    ON profil_cit (obowiazuje_do)
    WHERE obowiazuje_do IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_profil_cit_nakladanie_insert
BEFORE INSERT ON profil_cit
WHEN EXISTS (
    SELECT 1 FROM profil_cit
     WHERE NEW.obowiazuje_od <= COALESCE(obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Kartoteki CIT nie mogą się nakładać — dzień wspólny dwóm wierszom miałby dwie stawki naraz.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_cit_nakladanie_update
BEFORE UPDATE OF obowiazuje_od, obowiazuje_do ON profil_cit
WHEN EXISTS (
    SELECT 1 FROM profil_cit
     WHERE id <> NEW.id
       AND NEW.obowiazuje_od <= COALESCE(obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Kartoteki CIT nie mogą się nakładać — dzień wspólny dwóm wierszom miałby dwie stawki naraz.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_cit_entity_id
AFTER INSERT ON profil_cit
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE profil_cit
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- ==========================================================
-- (B) EWIDENCJA RÓŻNIC MIĘDZY WYNIKIEM RACHUNKOWYM A PODATKOWYM
-- ==========================================================
--
-- Sedno. Dochód podatkowy spółki NIE jest osobnym rachunkiem
-- prowadzonym obok ksiąg — jest wynikiem rachunkowym skorygowanym o
-- pozycje, które księgi ujmują inaczej niż ustawa podatkowa. Program ma
-- tę listę korekt POKAZAĆ, bo dokładnie o nią pyta kontrola i dokładnie
-- ona jest treścią pracy księgowego przy CIT-8.
--
-- KAŻDA KOREKTA JEST WPISEM, ŻADNA NIE JEST REGUŁĄ W KODZIE. To jest
-- warunek postawiony paczce wprost i ma konkretny powód: „koszty
-- niestanowiące kosztów uzyskania przychodu" nie są zbiorem, który da
-- się wyliczyć z planu kont. Ta sama reprezentacja (poczęstunek,
-- odsetki budżetowe, kara umowna) bywa kosztem podatkowym albo nie
-- bywa, zależnie od okoliczności zdarzenia, o których księga nie wie.
-- Program, który by je rozpoznawał po numerze konta, myliłby się cicho
-- i w jedną stronę — zaniżałby podatek.
--
-- CZEGO TU NIE MA I DLACZEGO: różnicy amortyzacyjnej. Różnica między
-- odpisem bilansowym a podatkowym jest w całości WYPROWADZALNA z
-- kartoteki środka trwałego (dwie stawki, wartość początkowa, data
-- przyjęcia) i liczy ją `ksiegi.amortyzacja.RataAmortyzacji.roznica`.
-- Zapisana tu jako wiersz byłaby DRUGIM źródłem prawdy, które
-- rozjeżdża się przy pierwszej zmianie stawki bilansowej — a zmiana
-- stawki bilansowej jest dozwolona (`ksiegi.amortyzacja.
-- ustal_stawke_bilansowa`). Ten sam argument stoi przy planie
-- amortyzacji, który też jest liczony, a nie przechowywany.
--
-- KIERUNKU KOREKTY NIE MA W KOLUMNIE i to też jest rozstrzygnięcie.
-- Kierunek jest własnością RODZAJU, nie wiersza: koszt niestanowiący
-- kosztu uzyskania przychodu zwiększa dochód podatkowy zawsze, a nie
-- czasem. Kolumna `kierunek` obok `rodzaj` byłaby polem, które da się
-- wypełnić sprzecznie z rodzajem — i wtedy trzeba by ją związać
-- `CHECK`-iem z rodzajem, czyli przepisać tę samą wiedzę dwa razy.
-- Kierunek mieszka w katalogu `podatki.cit.RODZAJE_ROZNIC`, a rozjazd
-- między tym katalogiem a `CHECK`-iem niżej odbija się natychmiast:
-- zapis wartości spoza `CHECK` nie przejdzie, odczyt wartości spoza
-- katalogu podniesie wyjątek z nazwą kolumny (wzorzec `ksiegi.polityka
-- ._dozwolona`).
--
-- KWOTA W GROSZACH, ZAWSZE DODATNIA. Grosze jako `INTEGER`, bo tak
-- trzyma kwoty cała księga (`zapis.kwota_grosze`, migracja 0033) i bo
-- suma korekt musi się zgadzać co do grosza z różnicą między wynikiem
-- rachunkowym a podatkowym — to jest kotwica testu. Dodatnia,
-- bo kwota ujemna cicho odwróciłaby kierunek korekty; ten sam powód, dla
-- którego `podatki.wplaty.zapisz` odmawia wpłaty ujemnej.

CREATE TABLE IF NOT EXISTS roznica_podatkowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Okres obrotowy, nie rok. Rok podatkowy spółki jest PARĄ DAT
    -- pierwszy okres wolno połączyć z rokiem następnym, a
    -- ewidencja kluczowana rokiem nie umiałaby opisać takiego okresu.
    okres_id INTEGER NOT NULL REFERENCES okres_obrotowy (id),

    -- Dzień zdarzenia, którego korekta dotyczy — potrzebny do zaliczek:
    -- zaliczka za sierpień liczy dochód narastająco DO sierpnia, więc
    -- korekta z listopada nie ma prawa do niej wejść.
    data_ujecia TEXT NOT NULL CHECK (date(data_ujecia) IS data_ujecia),

    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'nkup',
        'przychod_niepodatkowy',
        'koszt_podatkowy_spoza_ksiag',
        'przychod_podatkowy_spoza_ksiag'
    )),

    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),

    opis TEXT NOT NULL CHECK (trim(opis) <> ''),

    -- Przepis, z którego korekta wynika. NOT NULL, bo korekta bez
    -- podstawy prawnej jest liczbą dopisaną do dochodu bez powodu — a
    -- to jest dokładnie ten wiersz, o który kontrola zapyta pierwszy.
    podstawa_prawna TEXT NOT NULL CHECK (trim(podstawa_prawna) <> ''),

    -- Dekret, którego korekta dotyczy. Opcjonalny: korekta „przychód
    -- podatkowy spoza ksiąg" z definicji nie ma dekretu, bo gdyby
    -- miała, byłaby w księgach.
    dekret_id INTEGER REFERENCES dekret (id),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_roznica_podatkowa_okres
    ON roznica_podatkowa (okres_id, data_ujecia);

CREATE TRIGGER IF NOT EXISTS trg_roznica_podatkowa_entity_id
AFTER INSERT ON roznica_podatkowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE roznica_podatkowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Data ujęcia musi mieścić się w okresie, do którego wiersz przypisano.
-- Bez tego więzu korekta z grudnia 2028 przypisana do okresu 2027
-- weszłaby do dochodu roku, w którym się nie zdarzyła, a zaliczki
-- policzone narastająco „do miesiąca" po prostu by jej nie zobaczyły —
-- czyli suma miesięcy nie zgadzałaby się z rokiem i nikt by nie wiedział
-- dlaczego.
CREATE TRIGGER IF NOT EXISTS trg_roznica_podatkowa_data_w_okresie_insert
BEFORE INSERT ON roznica_podatkowa
WHEN NEW.data_ujecia NOT BETWEEN
        (SELECT data_od FROM okres_obrotowy WHERE id = NEW.okres_id)
    AND (SELECT data_do FROM okres_obrotowy WHERE id = NEW.okres_id)
BEGIN
    SELECT RAISE(ABORT,
        'Dzień ujęcia różnicy podatkowej leży poza okresem obrotowym, do którego wiersz przypisano.');
END;

-- TWARDOŚĆ ZAMKNIĘCIA, ta sama zasada co w migracji 0036. Okres
-- zamknięty jest zamknięty także dla ewidencji podatkowej: dochód
-- podatkowy roku zamkniętego wszedł do zeznania, a korekta dopisana po
-- fakcie zmieniałaby liczbę już złożoną — bez śladu i bez korekty
-- zeznania. Wyzwalacz, a nie sprawdzenie w warstwie usług, bo
-- sprawdzenie w Pythonie nie widzi ani ręcznego SQL-a, ani kodu
-- dopisanego za rok.
CREATE TRIGGER IF NOT EXISTS trg_roznica_podatkowa_nie_w_zamknietym_insert
BEFORE INSERT ON roznica_podatkowa
WHEN EXISTS (SELECT 1 FROM zamkniecie_okresu WHERE okres_id = NEW.okres_id)
BEGIN
    SELECT RAISE(ABORT,
        'Okres obrotowy jest zamknięty — ewidencji różnic podatkowych już się w nim nie zmienia.');
END;

CREATE TRIGGER IF NOT EXISTS trg_roznica_podatkowa_nie_w_zamknietym_update
BEFORE UPDATE ON roznica_podatkowa
WHEN EXISTS (SELECT 1 FROM zamkniecie_okresu WHERE okres_id = OLD.okres_id)
BEGIN
    SELECT RAISE(ABORT,
        'Okres obrotowy jest zamknięty — ewidencji różnic podatkowych już się w nim nie zmienia.');
END;

CREATE TRIGGER IF NOT EXISTS trg_roznica_podatkowa_nie_w_zamknietym_delete
BEFORE DELETE ON roznica_podatkowa
WHEN EXISTS (SELECT 1 FROM zamkniecie_okresu WHERE okres_id = OLD.okres_id)
BEGIN
    SELECT RAISE(ABORT,
        'Okres obrotowy jest zamknięty — ewidencji różnic podatkowych już się w nim nie zmienia.');
END;


-- ==========================================================
-- (C) `wplata.rodzaj` DOPUSZCZA 'zaliczka_cit'
-- ==========================================================
--
-- Zasada: „ewidencja faktycznych wpłat (rozszerzenie
-- `podatki/wplaty.py` o rodzaj «zaliczka CIT» —
-- obowiązuje tak samo: pusty rejestr znaczy
-- «nie zapłacono»)".
--
-- Bez tej zmiany spółka nie ma gdzie zapisać, że zaliczkę zapłaciła, i
-- `podatki wplata dodaj --rodzaj zaliczka_cit` odbiłoby się o
-- `IntegrityError` z silnika bazy zamiast czytelnej odmowy domenowej —
-- dokładnie ten tryb awarii, który migracja 0029 naprawiała dla VAT-u.
--
-- SQLite nie umie zmienić `CHECK` istniejącej kolumny bez przebudowy
-- całej tabeli. Definicja niżej to definicja ODCZYTANA NA ŻYWO ze
-- `sqlite_master` bazy zmigrowanej do 0036 włącznie (nie z pamięci i
-- nie z migracji 0029), z jedną zmianą: czwartą wartością w `CHECK`.
-- Przebudowa w SQLite nie kopiuje niczego, czego się jawnie nie
-- wypisze — ani kolumn, ani indeksów, ani wyzwalaczy; wszystkie trzy
-- indeksy i wyzwalacz `trg_wplata_entity_id` są odtworzone niżej
-- dosłownie.

PRAGMA foreign_keys = OFF;

CREATE TABLE wplata_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('skladka_zdrowotna', 'zaliczka_pit', 'vat', 'zaliczka_cit')),
    data_wplaty TEXT NOT NULL CHECK (length(data_wplaty) = 10),
    okres TEXT NOT NULL CHECK (length(okres) = 7),
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    -- migracja 0016 — znacznik podmiotu.
    entity_id TEXT NOT NULL DEFAULT '',
    -- migracja 0026 — opcjonalne wiązanie z pozycją wyciągu bankowego
    -- (uzgodnienie wpłaty z bankiem) i pewność tego wiązania; CHECK
    -- pilnuje, że oba pola są albo razem puste, albo razem wypełnione.
    wyciag_pozycja_id INTEGER REFERENCES wyciag_pozycja (id),
    pewnosc_uzgodnienia TEXT
        CHECK (
            (wyciag_pozycja_id IS NULL AND pewnosc_uzgodnienia IS NULL)
            OR (wyciag_pozycja_id IS NOT NULL
                AND pewnosc_uzgodnienia IS NOT NULL
                AND pewnosc_uzgodnienia IN ('pewne', 'niepewne'))
        )
);

INSERT INTO wplata_nowa (
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia
)
SELECT
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia
FROM wplata;

DROP TABLE wplata;
ALTER TABLE wplata_nowa RENAME TO wplata;

CREATE INDEX idx_wplata_rodzaj_data ON wplata (rodzaj, data_wplaty);
CREATE INDEX idx_wplata_rodzaj_okres ON wplata (rodzaj, okres);

CREATE UNIQUE INDEX uq_wplata_wyciag_pozycja
    ON wplata (wyciag_pozycja_id)
    WHERE wyciag_pozycja_id IS NOT NULL;

CREATE TRIGGER trg_wplata_entity_id
AFTER INSERT ON wplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

PRAGMA foreign_keys = ON;
