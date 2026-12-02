-- Migracja 0026: fundament pod kartoteki (ekrany 19–22, 24, 26).
--
-- Kontrakty ekranów z 
-- opisują cztery kartoteki i dwie historie, pod którymi nie ma ani
-- jednej tabeli. Audyt ekranów sprawdził to czytaniem plików, nie
-- dokumentacji, i wyszło, że brakuje nie funkcji, tylko schematu:
--
--   * ekran 19 — środek trwały ma w bazie wyłącznie dane amortyzacyjne;
--     numeru inwentarzowego, lokalizacji i osoby odpowiedzialnej nie ma
--     gdzie zapisać, więc formularz z makiety by je wyrzucił;
--   * ekran 20 — RACHUNKI WŁASNE FIRMY nie istnieją jako byt. Numer
--     rachunku żyje wyłącznie jako `wyciag_pozycja.rachunek_wlasny`,
--     powtarzany przy każdym imporcie;
--   * ekran 21 — forma opodatkowania nie jest w tym programie daną,
--     tylko założeniem wbudowanym w silnik;
--   * ekran 22 — nie brakuje jednej tabeli, tylko całego pojęcia osoby
--     ubezpieczonej (`grep -rniE "pesel"` po `src/eliczydlo/` dawał
--     zero trafień);
--   * ekran 24 — zmiana ustawień firmy nie zostawia trwałego śladu z
--     datą obowiązywania;
--   * ekran 26 — backup bez zapisanego odtworzenia nie jest backupem.
--
-- CZTERY ZASADY, KTÓRE TĘ MIGRACJĘ WIĄŻĄ
--
-- 1. Blokada w schemacie przed blokadą w kodzie. Rozstrzygnięcie z
--    migracji 0025: jeżeli coś ma być unikalne albo niepuste, pilnuje
--    tego indeks i NOT NULL, a nie Python. Kod dopisany za rok i ręczny
--    SQL też muszą się o to odbić.
-- 2. Migracja ODMAWIA, gdy stan bazy jest już zły — nigdy nie kasuje
--    danych, żeby przejść. Wzorzec straży: TEMP tabela z wyzwalaczem
--    `RAISE(ABORT, ...)`, bo `core/db.py` stosuje migracje przez
--    `executescript` i nie ma miejsca na warunek w Pythonie.
-- 3. Kolumna NULL-owalna to decyzja, nie wygoda. Każda taka kolumna ma
--    tu napisane, co znaczy jej NULL i dlaczego czytelnik go przeżyje.
--    Osobno pilnowane jest to, żeby NULL w dacie znaczył "obowiązuje
--    nadal" (czyli NALEŻY do każdego późniejszego okresu), a nie "nie
--    ten okres" — na tym rozjeździe wywróciły się już w tym programie
--    dwie funkcje i jedna bramka.
-- 4. Zero kwot i zero terminów przepisowych w schemacie. Profil
--    podatkowy i ubezpieczeniowy trzymają STAN PODATNIKA, nie stawki i
--    nie limity. Stawki mają `podatki/rejestr_regul.py` ze źródłem i
--    datą sprawdzenia; tam się zmieniają razem z ustawą, tu musiałyby
--    być poprawiane migracją.
--
-- CZEGO TA MIGRACJA CELOWO NIE ROBI
--
--   * Nie zakłada tabeli PŁATNIKÓW SKŁADEK. Makieta ekranu 22 pokazuje
--     dwóch płatników o TYM SAMYM NIP-ie (`Anna Kowalska /
--     Właściciel` i `Kowalski.example / Płatnik składek`) — to jeden
--     płatnik pokazany dwa razy w dwóch rolach. Tabela z dwoma
--     wierszami o jednym NIP-ie ociera się o wielopodmiotowość, którą
--     ten program rozstrzygnął jako OSOBNA BAZA NA PODMIOT (migracja
--     0016, `podmiot` z `CHECK (id = 1)`). Rolę niesie
--     `ubezpieczony.rola`.
--   * Nie zakłada tabeli pod `uslugi.diagnostyka.eksportuj_pakiet` —
--     pakiet diagnostyczny wymaga redaktora danych wrażliwych, którego
--     nie ma.
--   * Nie zapisuje w schemacie żadnego terminu ustawowego. Sześć
--     miesięcy "ulgi na start" (art. 18 ust. 1 ustawy o Prawie
--     przedsiębiorców) NIE jest tu CHECK-iem: to przepis, a przepisy w
--     tym programie mieszkają w rejestrze reguł z datą obowiązywania.
--     CHECK trzeba by zmieniać migracją przy każdej nowelizacji, a
--     wiersze wpisane pod starym brzmieniem zostałyby w bazie i tak.
--
-- OSTRZEŻENIE, KTÓRE NALEŻY DO WŁAŚCICIELA, A NIE DO SCHEMATU
--
-- Sama tabela `profil_podatkowy` z wartością `skala` w polu
-- `forma_opodatkowania` STWORZY EKRAN, KTÓRY KŁAMIE: kartoteka pokaże
-- "PIT skala podatkowa", a silnik dalej policzy 19% i 4,9%, bo
-- `podatki/obliczenia.py`, `podatki/deklaracja.py`,
-- `podatki/pit36l_roczny.py` i `podatki/skladka_roczna.py` są napisane
-- pod jeden wariant. Tabela jest warunkiem KONIECZNYM, nie
-- wystarczającym. Dopóki `podatki.profil.obowiazujacy` nie zacznie być
-- wołane zamiast założeń, wolno tu zapisać wyłącznie ten profil, który
-- odpowiada temu, co silnik naprawdę liczy.
--
-- Ta sama uwaga dotyczy `okres_ubezpieczenia.kod_tytulu`: dziś
-- `uslugi/podatki.py` ma jeden zaszyty napis
-- `KOD_TYTULU_UBEZPIECZENIA_DRA`, bez daty i bez historii.


-- =====================================================================
-- 1. STRAŻE — migracja odmawia, zamiast po cichu naprawiać
-- =====================================================================
--
-- Obie straże stoją PRZED jakimkolwiek DDL. `executescript` wykonuje
-- instrukcje po kolei w autocommit, więc awaria w środku pliku zostawia
-- bazę w połowie zmigrowaną, a `schema_migrations` bez wiersza —
-- powtórne uruchomienie rozbiłoby się wtedy o `ALTER TABLE ADD COLUMN`,
-- które nie ma `IF NOT EXISTS`. Dlatego wszystko, co może odmówić,
-- odmawia zanim cokolwiek się zmieni.
--
-- Obiekty straży są `TEMP`, więc w pliku bazy nie zostaje po nich nic —
-- także wtedy, gdy migracja padnie.

CREATE TEMP TABLE IF NOT EXISTS _migracja_0026_straz (powod TEXT);

CREATE TEMP TRIGGER IF NOT EXISTS _migracja_0026_odmowa
BEFORE INSERT ON _migracja_0026_straz
BEGIN
    SELECT RAISE(ABORT,
        'Migracja 0026 nie może przejść — baza jest już w stanie, którego ta migracja nie ma prawa poprawić sama.
Powód jest w kolumnie `powod` wstawianego wiersza; obie możliwe przyczyny opisane niżej.

(A) `rachunek_wlasny`: w tabeli `wyciag_pozycja` są DWA RÓŻNE ZAPISY TEGO SAMEGO rachunku własnego (różnią się wyłącznie spacjami, myślnikami albo prefiksem PL). Migracja zasiewa z nich kartotekę rachunków własnych, a kartoteka trzyma jeden wiersz na jeden rachunek. Zgadywanie, który zapis jest tym właściwym, wpisałoby do kartoteki numer, na który nikt nie przelewał.
CO ZROBIĆ: ujednolicić zapis rachunku w wyciągach (jedna postać dla wszystkich pozycji tego samego rachunku), po czym uruchomić migrację ponownie. Wiersze wyciągu zostają nietknięte — migracja niczego z nich nie kasuje.

(B) `dokument`: jakiś wiersz `dokument` wskazuje przez `poprzednia_wersja_id` na wiersz, którego nie ma. Migracja przebudowuje tę tabelę (poszerza słownik `encja_typ` o `srodek_trwaly`) i przepisuje łańcuchy wersji jeden do jednego; wiszące wskazanie musiałaby albo zgubić, albo wywalić się w połowie przebudowy. Dokument księgowy przechowuje się pięć lat i pytanie "co dokładnie miałem w ręku, kiedy księgowałem" musi mieć odpowiedź także po korekcie — więc łańcucha wersji nie wolno uciąć po cichu.
CO ZROBIĆ: odnaleźć wiersz (`SELECT id, poprzednia_wersja_id FROM dokument WHERE poprzednia_wersja_id IS NOT NULL AND poprzednia_wersja_id NOT IN (SELECT id FROM dokument)`) i rozstrzygnąć, czy brakujący dokument da się odzyskać, czy wskazanie było błędne.');
END;

-- (A) Dwa zapisy tego samego rachunku własnego w wyciągach.
--
-- Normalizacja jest tu wypisana wprost, bo ta sama musi obowiązywać w
-- indeksie unikalności niżej: zdejmujemy spacje, myślniki i kropki,
-- podnosimy do wielkich liter i ucinamy WIODĄCY prefiks `PL`. Prefiks
-- ucinamy dlatego, że polski numer rachunku (NRB) pisze się w obrocie
-- raz z `PL`, raz bez, i oba zapisy oznaczają ten sam rachunek.
INSERT INTO _migracja_0026_straz (powod)
SELECT 'rachunek_wlasny'
  FROM (
        SELECT DISTINCT rachunek_wlasny AS r
          FROM wyciag_pozycja
         WHERE trim(rachunek_wlasny) <> ''
       )
 GROUP BY CASE
            WHEN upper(replace(replace(replace(r, ' ', ''), '-', ''), '.', '')) LIKE 'PL%'
            THEN substr(upper(replace(replace(replace(r, ' ', ''), '-', ''), '.', '')), 3)
            ELSE upper(replace(replace(replace(r, ' ', ''), '-', ''), '.', ''))
          END
HAVING COUNT(*) > 1;

-- (B) Wiszące wskazanie poprzedniej wersji dokumentu.
INSERT INTO _migracja_0026_straz (powod)
SELECT 'dokument.poprzednia_wersja_id'
  FROM dokument
 WHERE poprzednia_wersja_id IS NOT NULL
   AND poprzednia_wersja_id NOT IN (SELECT id FROM dokument)
 LIMIT 1;

DROP TRIGGER _migracja_0026_odmowa;
DROP TABLE _migracja_0026_straz;


-- =====================================================================
-- 2. Środek trwały — dane kartotekowe (ekran 19)
-- =====================================================================
--
-- Ewidencja z migracji 0003 zna wyłącznie to, co potrzebne do policzenia
-- odpisu, a 0022 i 0024 dołożyły pola JPK_ST i zbycie. Kartoteka pyta o
-- co innego: gdzie ten składnik stoi, kto za niego odpowiada i pod jakim
-- numerem inwentarzowym widnieje na spisie.
--
-- WSZYSTKIE OSIEM KOLUMN JEST NULL-OWALNYCH i to jest decyzja, nie
-- wygoda: składniki przyjęte przed tą migracją tych danych nie mają, bo
-- nikt ich nie zbierał. Wpisanie im czegokolwiek ("pewnie w biurze",
-- "pewnie właściciel") byłoby wymyśleniem treści ewidencji. Czytelnik
-- karty (`kpir.srodki_trwale.karta_skladnika`) dostaje `None` i pokazuje
-- puste pole jako BRAK, nigdy jako wartość zastępczą — tak samo jak
-- generator JPK_ST z migracji 0022 odmawia zamiast zgadywać.
--
-- `numer_inwentarzowy` NIE jest generowany przez bazę i nie ma
-- domyślnej wartości. Numer nadaje właściciel na spisie z natury i musi
-- się zgadzać z naklejką na sprzęcie; program, który nadałby swój,
-- rozjechałby ewidencję ze stanem faktycznym przy pierwszym spisie.

ALTER TABLE srodek_trwaly ADD COLUMN numer_inwentarzowy TEXT
    CHECK (numer_inwentarzowy IS NULL OR trim(numer_inwentarzowy) <> '');

ALTER TABLE srodek_trwaly ADD COLUMN opis TEXT;

ALTER TABLE srodek_trwaly ADD COLUMN lokalizacja TEXT;

ALTER TABLE srodek_trwaly ADD COLUMN miejsce_uzytkowania TEXT;

-- Napis opisowy, a NIE referencja do konta użytkownika. Uprawnienia i
-- wielouserowość są poza zakresem a w działalności jednoosobowej
-- "odpowiedzialny" jest informacją dla spisu, nie podmiotem uprawnień.
ALTER TABLE srodek_trwaly ADD COLUMN osoba_odpowiedzialna TEXT;

ALTER TABLE srodek_trwaly ADD COLUMN stan_techniczny TEXT;

ALTER TABLE srodek_trwaly ADD COLUMN numer_rejestracyjny TEXT;

-- Bez CHECK-u na 17 znaków. Norma ISO 3779 obowiązuje pojazdy od 1981
-- roku; maszyny budowlane i pojazdy sprowadzone spoza UE bywają
-- oznaczone krócej, a ewidencja środków trwałych obejmuje i jedne, i
-- drugie. Prawdziwym więzem jest tu NIEPOWTARZALNOŚĆ, nie długość —
-- i ta jest pilnowana indeksem niżej.
ALTER TABLE srodek_trwaly ADD COLUMN numer_vin TEXT
    CHECK (numer_vin IS NULL OR trim(numer_vin) <> '');

-- Numer inwentarzowy jest niepowtarzalny — na tym polega spis z natury.
-- Indeks CZĘŚCIOWY, bo zwykły UNIQUE nie zrobiłby tu tego, co trzeba:
-- w SQLite dwa NULL-e w UNIQUE NIE kolidują ze sobą, więc formalnie
-- przeszłoby i tak, ale warunek mówi wprost, że wiersze bez numeru są z
-- unikalności WYŁĄCZONE, zamiast zostawiać to niepisanej właściwości
-- silnika (ta sama lekcja co w 0025).
CREATE UNIQUE INDEX IF NOT EXISTS uq_srodek_trwaly_numer_inwentarzowy
    ON srodek_trwaly (numer_inwentarzowy)
    WHERE numer_inwentarzowy IS NOT NULL;

-- Jeden pojazd to jeden składnik. Dwa wiersze o tym samym VIN-ie
-- oznaczają albo podwójne przyjęcie (i podwójną amortyzację tego samego
-- auta w kosztach), albo pomyłkę przy przepisywaniu.
CREATE UNIQUE INDEX IF NOT EXISTS uq_srodek_trwaly_numer_vin
    ON srodek_trwaly (numer_vin)
    WHERE numer_vin IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_srodek_trwaly_lokalizacja
    ON srodek_trwaly (lokalizacja);


-- =====================================================================
-- 3. Rachunki bankowe — kartoteka rachunków własnych i kontrahentów
--    (ekran 20)
-- =====================================================================
--
-- Rachunki KONTRAHENTÓW mają już oparcie: `weryfikacja_rachunku`
-- (migracja 0018) trzyma każde sprawdzenie na białej liście VAT.
-- Rachunki WŁASNE nie mają żadnego — `wyciag_pozycja.rachunek_wlasny`
-- to `TEXT NOT NULL` powtarzany w każdej pozycji wyciągu, bez nazwy
-- banku, waluty, statusu i bez pojęcia rachunku domyślnego.
--
-- Ta tabela jest kartoteką, a nie rejestrem transakcji: jeden wiersz na
-- jeden rachunek, niezależnie od tego, ile pozycji wyciągu go wymienia.

CREATE TABLE IF NOT EXISTS rachunek_bankowy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    wlasciciel_typ TEXT NOT NULL
        CHECK (wlasciciel_typ IN ('wlasny', 'kontrahent')),

    -- NULL = NIP właściciela nieznany, i to jest stan realny, nie
    -- brakoróbstwo: rachunek zasiany z wyciągu bankowego przychodzi bez
    -- żadnej danej o właścicielu poza numerem. Czytelnik MUSI ten NULL
    -- przeżyć — wykaz podatników VAT odpowiada wyłącznie na parę
    -- NIP + numer rachunku, więc rachunek bez NIP-u pokazuje się jako
    -- `niesprawdzony` i przycisk sprawdzenia jest wyłączony Z PODANYM
    -- POWODEM (stan 7 kontraktu ekranu 20). Nigdy podstawiony NIP firmy.
    wlasciciel_nip TEXT,

    wlasciciel_nazwa TEXT NOT NULL CHECK (trim(wlasciciel_nazwa) <> ''),

    -- Numer w postaci, w jakiej podał go człowiek albo plik wyciągu —
    -- ta sama zasada co `weryfikacja_rachunku.rachunek` w 0018.
    iban TEXT NOT NULL CHECK (trim(iban) <> ''),

    -- Klucz porównań, liczony PRZEZ BAZĘ, nie przez Pythona. Kolumna
    -- generowana zamiast zwykłej dlatego, że normalizacja musi być
    -- niepodważalna: gdyby liczył ją kod, dwa miejsca zapisujące
    -- rachunek (formularz kartoteki i import wyciągu) mogłyby ją policzyć
    -- inaczej i unikalność przestałaby cokolwiek znaczyć.
    --
    -- Zdejmowane są spacje, myślniki i kropki, a z początku WIODĄCY
    -- `PL` — bo polski NRB pisze się w obrocie raz z prefiksem, raz bez,
    -- i oba zapisy oznaczają ten sam rachunek. Rachunek zagraniczny bez
    -- swojego prefiksu krajowego nie jest IBAN-em w ogóle, więc dla
    -- niego ta para nie może powstać.
    iban_znormalizowany TEXT GENERATED ALWAYS AS (
        CASE
            WHEN upper(replace(replace(replace(iban, ' ', ''), '-', ''), '.', '')) LIKE 'PL%'
            THEN substr(upper(replace(replace(replace(iban, ' ', ''), '-', ''), '.', '')), 3)
            ELSE upper(replace(replace(replace(iban, ' ', ''), '-', ''), '.', ''))
        END
    ) VIRTUAL,

    -- NULL = nazwa banku nieznana. Program nie ma tablicy kodów
    -- rozliczeniowych i nie wyprowadzi nazwy banku z numeru rachunku, a
    -- rachunek zasiany z wyciągu przychodzi bez niej. Ekran pokazuje
    -- wtedy brak, nie zgadniętą nazwę.
    nazwa_banku TEXT,

    -- NULL = waluta nieznana, i to NIE jest to samo co PLN. Plik wyciągu
    -- CSV nie niesie waluty rachunku (`bank/profil_csv.py` nie ma takiej
    -- kolumny), więc rachunek zasiany z wyciągu jej nie zna. Podstawienie
    -- `PLN` byłoby zgadywaniem akurat dla rachunku walutowego — a makieta
    -- ekranu 20 pokazuje wśród rachunków własnych jeden EUR.
    -- Kartoteka wypełniana z formularza walutę zna i ją zapisuje.
    waluta TEXT CHECK (waluta IS NULL OR waluta GLOB '[A-Z][A-Z][A-Z]'),

    zrodlo TEXT NOT NULL
        CHECK (zrodlo IN ('recznie', 'import_z_banku', 'biala_lista')),

    -- Rachunek się DEZAKTYWUJE, nie kasuje. Rachunek widniejący na
    -- zaksięgowanym wyciągu albo na sprawdzeniu z białej listy nie może
    -- zniknąć — zniknąłby z nim ślad, na jaki numer poszła zapłata.
    aktywny INTEGER NOT NULL DEFAULT 1 CHECK (aktywny IN (0, 1)),
    powod_dezaktywacji TEXT,

    -- Domyślny może być wyłącznie rachunek WŁASNY: "domyślny" znaczy
    -- "ten, którym firma płaci i na który przyjmuje", a nie "ulubiony
    -- kontrahent".
    --
    -- Dezaktywowany rachunek też nie może być domyślny: to sprzeczność,
    -- której nie da się wyświetlić uczciwie na żadnym ekranie.
    domyslny INTEGER NOT NULL DEFAULT 0
        CHECK (domyslny IN (0, 1))
        CHECK (domyslny = 0 OR wlasciciel_typ = 'wlasny')
        CHECK (domyslny = 0 OR aktywny = 1),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Jeden rachunek = jeden wiersz. IBAN jest z definicji niepowtarzalny w
-- skali świata; dwa wiersze o tym samym numerze to albo podwójne
-- dopisanie, albo dwie sprzeczne nazwy właściciela dla jednego konta.
CREATE UNIQUE INDEX IF NOT EXISTS uq_rachunek_bankowy_iban
    ON rachunek_bankowy (iban_znormalizowany);

-- NAJWYŻEJ JEDEN RACHUNEK DOMYŚLNY. Indeks częściowy, bo unikalność ma
-- obowiązywać wyłącznie wśród domyślnych: rachunków niedomyślnych
-- (`domyslny = 0`) może być dowolnie wiele i zwykły `UNIQUE (domyslny)`
-- zabroniłby dwóch takich. Warunek zawęża więz do jedynek.
--
-- Baza jest bazą JEDNEGO podmiotu (migracja 0016: osobna baza na
-- podmiot), więc "jeden domyślny" znaczy tu "jeden w ogóle", bez
-- zawężania po `entity_id`.
CREATE UNIQUE INDEX IF NOT EXISTS uq_rachunek_bankowy_domyslny
    ON rachunek_bankowy (domyslny)
    WHERE domyslny = 1;

CREATE INDEX IF NOT EXISTS idx_rachunek_bankowy_wlasciciel
    ON rachunek_bankowy (wlasciciel_typ, wlasciciel_nip);

CREATE TRIGGER IF NOT EXISTS trg_rachunek_bankowy_entity_id
AFTER INSERT ON rachunek_bankowy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rachunek_bankowy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Zasianie z tego, co program już wie — ta sama zasada co w 0019.
-- Numery rachunków własnych SĄ w bazie, tyle że rozsypane po pozycjach
-- wyciągów. Bez zasiania kartoteka startuje pusta, mimo że program
-- właśnie zaksięgował z tych rachunków kilkaset przelewów.
--
-- Zasiewane jest WYŁĄCZNIE to, co jest daną: numer rachunku (z wyciągu)
-- oraz nazwa i NIP właściciela (z tabeli `podmiot` — wyciąg dotyczy
-- rachunku firmowego, a baza należy do jednego podmiotu). Waluta i
-- nazwa banku zostają NULL-em, bo ich nikt nie zapisał.
--
-- Gdy `podmiot` jest pusty (świeża baza przed `podmiot zapisz`),
-- zasianie się nie odbywa: bez nazwy właściciela wiersz naruszyłby
-- `wlasciciel_nazwa NOT NULL`, a wstawienie tam napisu zastępczego
-- byłoby wymyśleniem właściciela rachunku.
INSERT INTO rachunek_bankowy (
    wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
    nazwa_banku, waluta, zrodlo, aktywny, domyslny
)
SELECT DISTINCT
    'wlasny',
    (SELECT entity_id FROM podmiot),
    (SELECT nazwa FROM podmiot),
    w.rachunek_wlasny,
    NULL,
    NULL,
    'import_z_banku',
    1,
    0
  FROM wyciag_pozycja AS w
 WHERE trim(w.rachunek_wlasny) <> ''
   AND EXISTS (SELECT 1 FROM podmiot);


-- =====================================================================
-- 4. Profil podatkowy — stan podatnika w czasie (ekran 21)
-- =====================================================================
--
-- Dziś forma opodatkowania nie jest w tym programie daną. `config.toml`
-- ma `[dzialalnosc] status_vat` i `[jpk] kod_urzedu_skarbowego` — JEDNĄ
-- WARTOŚĆ BEZ DATY I BEZ HISTORII, nadpisywaną. Makieta pokazuje cztery
-- okresy obowiązywania i przejście ze skali na liniowy.
--
-- EFFECTIVE DATING JEST TU WARUNKIEM SENSU, NIE OZDOBĄ. Profil bez daty
-- obowiązywania jest bezużyteczny przy pierwszej zmianie formy: zaliczkę
-- za marzec trzeba policzyć wedle tego, co obowiązywało w marcu, a nie
-- wedle tego, co użytkownik wybrał w listopadzie. Zakazany skrót
-- "hardcode roku bez effective dating" tworzy program, który po zmianie
-- formy przelicza wstecz zamknięte miesiące — a kontrakt ekranu mówi
-- wprost, że cichego przeliczenia zamkniętych okresów nie ma.
--
-- DWA ŹRÓDŁA PRAWDY. Ta tabela przejmuje `status_vat` i
-- `kod_urzedu_skarbowego` w całości. Zostawienie obu źródeł oznacza, że
-- kartoteka pokaże `VAT czynny` w tej samej chwili, gdy generator
-- JPK_V7M przeczyta z `config.toml` `niezarejestrowany`. Rozstrzygnięcie
-- należy do właściciela; schemat jest gotowy na przejęcie.

CREATE TABLE IF NOT EXISTS profil_podatkowy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- `date(x) IS x` przepuszcza wyłącznie poprawną datę ISO
    -- 'RRRR-MM-DD' i odrzuca zarówno '2026-13-01', jak i '01.01.2026'.
    -- Więz jest w schemacie, bo czytelnik tej kolumny woła
    -- `date.fromisoformat` i na byle czym innym dostaje `ValueError`
    -- w środku wyliczania zaliczki.
    --
    -- `IS`, a NIE `=`. Dla napisu, który datą nie jest, `date(x)` zwraca
    -- NULL, a `NULL = x` daje NULL — czyli warunek NIEPOTWIERDZONY,
    -- który CHECK w SQLite przepuszcza jak spełniony. Z równością ten
    -- więz nie łapałby niczego i wyglądałby na działający.
    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = OBOWIĄZUJE NADAL, czyli profil NALEŻY do każdego dnia od
    -- `obowiazuje_od` w przód. To jest przeciwieństwo "nie ten okres" —
    -- czytelnik, który potraktuje NULL jako "okres się nie zaczął" albo
    -- poda go do `date.fromisoformat`, wywróci wyliczenie zaliczki.
    -- Każde porównanie z tą kolumną MUSI iść przez
    -- `COALESCE(obowiazuje_do, '9999-12-31')` — tak, jak robią to
    -- wyzwalacze nakładania niżej.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    -- BEZ WARTOŚCI DOMYŚLNEJ i bez `DEFAULT 'liniowy'`. Program liczy
    -- dziś PIT-36L na sztywno, ale to jest ZAŁOŻENIE, a nie potwierdzony
    -- wybór podatnika ("czy podatek liniowy jest w
    -- ogóle skutecznie wybrany" — nieustalone, nie wolno zakładać).
    -- Profil bez potwierdzonej formy ma być NIEZAŁOŻONY, a nie założony
    -- z domysłem: warunku niepotwierdzonego nie wolno policzyć jako
    -- spełniony.
    forma_opodatkowania TEXT NOT NULL
        CHECK (forma_opodatkowania IN ('liniowy', 'skala', 'ryczalt')),

    status_vat TEXT NOT NULL
        CHECK (status_vat IN ('czynny', 'zwolniony', 'niezarejestrowany')),

    czestotliwosc_jpk TEXT NOT NULL
        CHECK (czestotliwosc_jpk IN ('miesieczna', 'kwartalna')),

    -- Kod urzędu jest wymagany: bez niego JPK_V7M nie powstanie i
    -- `Konfiguracja.kod_urzedu_skarbowego` podnosi `KonfiguracjaError`.
    -- Profil bez kodu byłby profilem, który nie pozwala złożyć niczego.
    kod_urzedu_skarbowego TEXT NOT NULL
        CHECK (trim(kod_urzedu_skarbowego) <> ''),
    nazwa_urzedu TEXT NOT NULL CHECK (trim(nazwa_urzedu) <> ''),
    adres_urzedu TEXT NOT NULL CHECK (trim(adres_urzedu) <> ''),

    -- NULL = NIP urzędu nieznany. Do złożenia deklaracji ani do JPK NIP
    -- urzędu nie jest potrzebny — jest na makiecie jako informacja przy
    -- przelewie. Wymaganie go zablokowałoby zapis profilu z powodu,
    -- który niczego nie blokuje naprawdę.
    nip_urzedu TEXT,

    -- ŻADNEJ STAWKI. "PIT liniowy 19%" to etykieta złożona z formy
    -- (stąd) i ze stawki z `podatki.rejestr_regul.wartosc(
    -- "pit_liniowy_stawka", na_dzien)` — bo 19% jest przepisem, a nie
    -- wyborem podatnika, i zmienia się bez pytania go o zdanie.

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Dwa profile nie mogą zaczynać się tego samego dnia — nie dałoby się
-- rozstrzygnąć, który obowiązuje.
CREATE UNIQUE INDEX IF NOT EXISTS uq_profil_podatkowy_od
    ON profil_podatkowy (obowiazuje_od);

-- NAJWYŻEJ JEDEN PROFIL OTWARTY (`obowiazuje_do IS NULL`).
--
-- Wyrażenie `(obowiazuje_do IS NULL)` w kluczu indeksu daje dla każdego
-- indeksowanego wiersza stałą 1, więc drugi taki wiersz odbija się o
-- unikalność. Zwykłe `UNIQUE (obowiazuje_do)` byłoby tu GORSZE NIŻ NIC:
-- w SQLite dwa NULL-e w UNIQUE nie kolidują ze sobą, więc dwa otwarte
-- profile przeszłyby przez taki więz bez oporu — dokładnie ta pułapka,
-- którą opisuje migracja 0025.
CREATE UNIQUE INDEX IF NOT EXISTS uq_profil_podatkowy_otwarty
    ON profil_podatkowy ((obowiazuje_do IS NULL))
    WHERE obowiazuje_do IS NULL;

-- Nakładanie się okresów. Indeks tego nie wyrazi (to warunek między
-- wierszami, nie w wierszu), więc pilnuje go wyzwalacz — nadal w
-- SCHEMACIE, nie w Pythonie: odbije się o niego także ręczny SQL.
--
-- `COALESCE(..., '9999-12-31')` jest tu sednem: profil otwarty
-- (`obowiazuje_do IS NULL`) należy do każdego późniejszego dnia, więc
-- nakłada się na wszystko, co zaczyna się po nim. Porównanie bez
-- COALESCE dałoby NULL, czyli warunek NIEPOTWIERDZONY, który SQL
-- potraktuje jak fałsz — i nakładający się okres wszedłby bez oporu.
CREATE TRIGGER IF NOT EXISTS trg_profil_podatkowy_nakladanie_insert
BEFORE INSERT ON profil_podatkowy
WHEN EXISTS (
    SELECT 1 FROM profil_podatkowy AS p
     WHERE NEW.obowiazuje_od <= COALESCE(p.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= p.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okres profilu podatkowego nachodzi na istniejący profil. Domknij poprzedni okres datą zakończenia, zanim założysz nowy — dwa profile obowiązujące tego samego dnia znaczą dwie różne zaliczki za ten sam miesiąc.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_podatkowy_nakladanie_update
BEFORE UPDATE OF obowiazuje_od, obowiazuje_do ON profil_podatkowy
WHEN EXISTS (
    SELECT 1 FROM profil_podatkowy AS p
     WHERE p.id <> NEW.id
       AND NEW.obowiazuje_od <= COALESCE(p.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= p.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniony okres profilu podatkowego nachodzi na inny profil. Domknij sąsiedni okres, zanim rozszerzysz ten.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_podatkowy_entity_id
AFTER INSERT ON profil_podatkowy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE profil_podatkowy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 5. Ubezpieczenia — osoba, okres, zakres składek, ulga (ekran 22)
-- =====================================================================
--
-- To jest najgłębszy brak z całego obszaru: nie brakowało jednej
-- tabeli, tylko całego pojęcia osoby ubezpieczonej. Program miał o ZUS-ie
-- jeden zaszyty napis (`uslugi.podatki.KOD_TYTULU_UBEZPIECZENIA_DRA`),
-- bez daty i bez możliwości zmiany, a makieta pokazuje przejście
-- 05 10 XX → 05 11 00 w konkretnym dniu.
--
-- Cztery tabele, bo to cztery różne byty o różnym czasie życia: osoba
-- żyje dłużej niż okres podlegania, okres ma wiele składek, a ulga jest
-- własnością okresu, nie osoby.

CREATE TABLE IF NOT EXISTS ubezpieczony (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    imie TEXT NOT NULL CHECK (trim(imie) <> ''),
    nazwisko TEXT NOT NULL CHECK (trim(nazwisko) <> ''),

    -- PESEL jest NOT NULL i to jest decyzja: identyfikatorem osoby wobec
    -- ZUS jest PESEL i bez niego nie da się złożyć ani zgłoszenia, ani
    -- raportu. Wiersz bez PESEL-u byłby wierszem, z którego nie wynika
    -- nic.
    --
    -- CHECK sprawdza KSZTAŁT (dokładnie jedenaście cyfr), nie sumę
    -- kontrolną: cyfra kontrolna to algorytm, a algorytm w CHECK-u SQL
    -- byłby nieczytelny i nie do poprawienia. Kształt odsiewa to, co
    -- odsiewa się najczęściej — numer wklejony ze spacjami, obcięty
    -- albo wpisany z myślnikami.
    --
    -- PESEL NIGDY NIE WRACA DO GUI W CAŁOŚCI (kontrakt ekranu 22:
    -- `pesel_zamaskowany`). Maskowanie robi warstwa odczytu, nie baza —
    -- baza musi trzymać wartość pełną, bo to ona idzie do ZUS.
    pesel TEXT NOT NULL
        CHECK (pesel GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'),

    rola TEXT NOT NULL
        CHECK (rola IN ('wlasciciel', 'osoba_wspolpracujaca', 'pracownik')),

    aktywny INTEGER NOT NULL DEFAULT 1 CHECK (aktywny IN (0, 1)),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Jedna osoba to jeden wiersz. Dwa wiersze o tym samym PESEL-u znaczą
-- dwa równoległe zestawy okresów ubezpieczenia dla jednego człowieka —
-- czyli dwie różne odpowiedzi na pytanie, jaką składkę zapłacić.
CREATE UNIQUE INDEX IF NOT EXISTS uq_ubezpieczony_pesel
    ON ubezpieczony (pesel);

CREATE TRIGGER IF NOT EXISTS trg_ubezpieczony_entity_id
AFTER INSERT ON ubezpieczony
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ubezpieczony
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


CREATE TABLE IF NOT EXISTS okres_ubezpieczenia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    -- Kod tytułu ubezpieczenia w postaci KANONICZNEJ: sześć cyfr bez
    -- spacji ('051100'). Makieta pokazuje '05 11 00', ale spacje są
    -- formatowaniem do czytania, a nie częścią kodu — trzymanie ich w
    -- bazie znaczyłoby, że '051100' i '05 11 00' to dwa różne tytuły.
    -- Rozbicie na grupy i rozwinięcie słowne robi słownik kodów w
    -- warstwie odczytu.
    kod_tytulu TEXT NOT NULL
        CHECK (kod_tytulu GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]'),

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = PODLEGA NADAL. Jak w profilu podatkowym: okres otwarty
    -- należy do każdego późniejszego miesiąca, a nie do żadnego.
    -- Czytelnik liczący składkę za sierpień musi znaleźć okres otwarty
    -- w styczniu — inaczej odmówi wyliczenia mimo poprawnych danych.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    -- Od czego liczy się podstawa składki zdrowotnej. Dziś to założenie
    -- wbudowane w `podatki.obliczenia.skladka_zdrowotna_miesieczna`,
    -- która przyjmuje wyłącznie dochód. Tu jest to DANA z datą.
    -- Bez kwot i bez stawek — te są w rejestrze reguł.
    podstawa_zdrowotnej TEXT NOT NULL
        CHECK (podstawa_zdrowotnej IN ('dochod', 'przychod', 'ryczalt')),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_okres_ubezpieczenia_osoba
    ON okres_ubezpieczenia (ubezpieczony_id, obowiazuje_od);

-- Najwyżej jeden OTWARTY okres na osobę — ta sama sztuczka z
-- wyrażeniem w kluczu co przy profilu podatkowym, tyle że zawężona do
-- osoby. Zwykły `UNIQUE (ubezpieczony_id, obowiazuje_do)` nie zadziała:
-- dwa NULL-e w UNIQUE nie kolidują.
CREATE UNIQUE INDEX IF NOT EXISTS uq_okres_ubezpieczenia_otwarty
    ON okres_ubezpieczenia (ubezpieczony_id)
    WHERE obowiazuje_do IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_okres_ubezpieczenia_nakladanie_insert
BEFORE INSERT ON okres_ubezpieczenia
WHEN EXISTS (
    SELECT 1 FROM okres_ubezpieczenia AS o
     WHERE o.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.obowiazuje_od <= COALESCE(o.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= o.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okres ubezpieczenia nachodzi na istniejący okres tej osoby. Domknij poprzedni okres datą zakończenia — dwa kody tytułu obowiązujące w tym samym miesiącu znaczą dwie różne składki za ten miesiąc.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_ubezpieczenia_nakladanie_update
BEFORE UPDATE OF ubezpieczony_id, obowiazuje_od, obowiazuje_do ON okres_ubezpieczenia
WHEN EXISTS (
    SELECT 1 FROM okres_ubezpieczenia AS o
     WHERE o.id <> NEW.id
       AND o.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.obowiazuje_od <= COALESCE(o.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= o.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniony okres ubezpieczenia nachodzi na inny okres tej osoby. Domknij sąsiedni okres, zanim rozszerzysz ten.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_ubezpieczenia_entity_id
AFTER INSERT ON okres_ubezpieczenia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE okres_ubezpieczenia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- Zakres składek jako WIERSZE, nie jako lista w jednej kolumnie.
-- 'Emerytalne, rentowe, wypadkowe, chorobowe, zdrowotne' zapisane
-- napisem wyglądałoby tak samo na ekranie i byłoby bezużyteczne przy
-- pytaniu "czy w marcu podlegał chorobowemu" — a to jest pytanie, które
-- rozstrzyga o prawie do zasiłku.
--
-- Klucz główny na parze (okres, składka) jest tu więzem, a nie
-- porządkiem: ta sama składka nie może być w okresie wymieniona dwa razy.
CREATE TABLE IF NOT EXISTS zakres_skladek_okresu (
    okres_ubezpieczenia_id INTEGER NOT NULL
        REFERENCES okres_ubezpieczenia (id),
    skladka TEXT NOT NULL CHECK (skladka IN (
        'emerytalne', 'rentowe', 'wypadkowe', 'chorobowe', 'zdrowotne'
    )),
    PRIMARY KEY (okres_ubezpieczenia_id, skladka)
);


CREATE TABLE IF NOT EXISTS ulga_skladkowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres_ubezpieczenia_id INTEGER NOT NULL
        REFERENCES okres_ubezpieczenia (id),

    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'ulga_na_start', 'preferencyjne_skladki', 'maly_zus_plus'
    )),

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = ulga trwa nadal. Ta sama zasada co wyżej.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    -- Podstawa prawna jest WYMAGANA, bo ulga bez wskazania przepisu jest
    -- twierdzeniem bez pokrycia — a to twierdzenie zmniejsza składkę i
    -- podlega kontroli. Treść przepisu należy do wpisującego; program
    -- nie podstawia tu domyślnej.
    --
    -- CZEGO TU CELOWO NIE MA: ograniczenia długości ulgi. Sześć miesięcy
    -- "ulgi na start" wynika z art. 18 ust. 1 ustawy o Prawie
    -- przedsiębiorców, czyli z PRZEPISU — a przepisy w tym programie
    -- mieszkają w `podatki/rejestr_regul.py` z datą obowiązywania i ze
    -- źródłem. CHECK trzeba by zmieniać migracją przy każdej
    -- nowelizacji, a wiersze wpisane pod starym brzmieniem zostałyby w
    -- bazie i tak. Odmowa należy do warstwy usług, która czyta regułę.
    podstawa_prawna TEXT NOT NULL CHECK (trim(podstawa_prawna) <> ''),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_ulga_skladkowa_okres
    ON ulga_skladkowa (okres_ubezpieczenia_id, obowiazuje_od);

-- Ta sama ulga nie może zaczynać się w okresie dwa razy.
CREATE UNIQUE INDEX IF NOT EXISTS uq_ulga_skladkowa_rodzaj_od
    ON ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, obowiazuje_od);

CREATE TRIGGER IF NOT EXISTS trg_ulga_skladkowa_entity_id
AFTER INSERT ON ulga_skladkowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ulga_skladkowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 6. Historia zmian ustawień firmy (ekran 24)
-- =====================================================================
--
-- `uslugi/ustawienia.py` już zapisuje zmianę do `dziennik_zdarzen`, ale
-- dziennik jest logiem audytowym, a nie ewidencją stanu: żeby
-- odpowiedzieć na pytanie "jaki adres firmy obowiązywał w dniu
-- wystawienia tej faktury", trzeba by rozpakowywać JSON z `dane_po`
-- każdego wpisu po kolei i ufać, że kształt tego JSON-a nigdy się nie
-- zmienił.
--
-- Effective dating nie jest tu ozdobą. Dane firmy zmienione w środku
-- roku muszą dać się odczytać NA DZIEŃ dokumentu, a nie tylko "jak jest
-- teraz" — faktura z marca ma nieść adres z marca, także wtedy, gdy
-- wydruk powstaje w listopadzie.

CREATE TABLE IF NOT EXISTS zmiana_ustawienia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Notacja `sekcja.pole` z `uslugi.ustawienia.ZmianaUstawienia`
    -- ('firma.nazwa', 'dzialalnosc.status_vat').
    klucz TEXT NOT NULL CHECK (trim(klucz) <> ''),

    z_wartosci TEXT NOT NULL,

    -- Zmiana, która niczego nie zmienia, nie jest zmianą — a w historii
    -- byłaby szumem nie do odróżnienia od zmiany prawdziwej.
    na_wartosc TEXT NOT NULL CHECK (na_wartosc <> z_wartosci),

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- Kiedy zmiana została zapisana — co bywa inną datą niż ta, od
    -- której obowiązuje, i o to właśnie chodzi w wersjonowaniu.
    zastosowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    -- NULL = zmiana zapisana poza warstwą usług (import, migracja,
    -- ręczny SQL) i nie ma wpisu w dzienniku, do którego dałoby się
    -- odesłać. Wiązanie jest wskazówką dla czytającego historię, nie
    -- warunkiem jej poprawności — dlatego brak wiązania nie może
    -- blokować zapisu samej zmiany.
    dziennik_wpis_id INTEGER REFERENCES dziennik_zdarzen (id),

    entity_id TEXT NOT NULL DEFAULT ''
);

-- Odczyt "co obowiązywało na dzień X" idzie po kluczu i dacie.
CREATE INDEX IF NOT EXISTS idx_zmiana_ustawienia_klucz
    ON zmiana_ustawienia (klucz, obowiazuje_od);

-- Jeden klucz nie może dostać dwóch różnych wartości obowiązujących od
-- tego samego dnia — nie dałoby się rozstrzygnąć, która wygrywa.
CREATE UNIQUE INDEX IF NOT EXISTS uq_zmiana_ustawienia_klucz_od
    ON zmiana_ustawienia (klucz, obowiazuje_od);

CREATE TRIGGER IF NOT EXISTS trg_zmiana_ustawienia_entity_id
AFTER INSERT ON zmiana_ustawienia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zmiana_ustawienia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 7. Historia kopii zapasowych (ekran 26)
-- =====================================================================
--
-- BACKUP BEZ ODTWORZENIA NIE JEST BACKUPEM. Jeżeli program ma
-- powiedzieć "ostatnie odtworzenie działało", musi mieć gdzie to
-- zapamiętać — dziś SHA-256 liczy się na żywo z pliku przy każdym
-- otwarciu ekranu, a fakt wysyłki nie zostaje nigdzie, bo
-- `core.backup.wyslij_do_celow` zwraca listę ścieżek wywołującemu i ta
-- lista ginie razem z procesem.
--
-- Jedna tabela na cztery rodzaje zdarzenia, a nie cztery tabele: to są
-- zdarzenia tego samego cyklu życia kopii, oglądane na jednym ekranie w
-- jednej osi czasu, i pytanie brzmi zawsze "co ostatnio i czy się udało".

CREATE TABLE IF NOT EXISTS kopia_zapasowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'zrzut',          -- `core.backup.zrob_snapshot`
        'integralnosc',   -- `PRAGMA integrity_check` na żywej bazie
        'odtworzenie',    -- `core.backup.probne_odtworzenie`
        'wysylka'         -- `core.backup.wyslij_do_celow`
    )),

    -- Wynik jest NOT NULL i to jest tu najważniejsze pole. Wpis o kopii,
    -- o której nie wiadomo, czy się udała, jest gorszy niż brak wpisu:
    -- kafel "Integralność: poprawna" postawiony na takim wierszu
    -- kłamałby dokładnie w tej jednej chwili, w której nie wolno.
    udane INTEGER NOT NULL CHECK (udane IN (0, 1)),

    -- NULL = zdarzenie nie dotyczy pojedynczego pliku zrzutu.
    -- `integralnosc` sprawdza BAZĘ ŻYWĄ, nie zrzut, więc nazwy pliku nie
    -- ma i nie może mieć. Czytelnik pokazuje wtedy zakres "baza",
    -- a nie pusty wiersz.
    nazwa_pliku TEXT,

    -- NULL = skrótu nie policzono. Zdarza się przy niepowodzeniu (nie ma
    -- czego liczyć) i przy `integralnosc`. Skrót zapisany jest pełny —
    -- to nie jest sekret, tylko skrót pliku właściciela.
    sha256 TEXT,

    -- NULL = rozmiar nieznany (jak wyżej).
    rozmiar_bajtow INTEGER CHECK (rozmiar_bajtow IS NULL OR rozmiar_bajtow >= 0),

    -- NULL = miejsce nie dotyczy. Dla `wysylka` jest to NAZWA CELU z
    -- `config.toml` ('gdrive-crypt:'), nigdy pełna ścieżka zdalna
    -- wewnątrz remote'u `crypt` — ta jest ukryta w konfiguracji rclone i
    -- program nie ma prawa jej ujawniać.
    lokalizacja TEXT,

    -- NULL = brak dodatkowego wyjaśnienia. Przy `udane = 0` powinna być
    -- treść błędu domenowego (`BackupError`), a nie surowy `stderr`
    -- rclone — ten bywa niesie fragmenty ścieżek zdalnych.
    szczegoly TEXT,

    wykonano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Odczyt do kafli: "ostatnie X" po każdym rodzaju.
CREATE INDEX IF NOT EXISTS idx_kopia_zapasowa_rodzaj
    ON kopia_zapasowa (rodzaj, wykonano_ts);

CREATE TRIGGER IF NOT EXISTS trg_kopia_zapasowa_entity_id
AFTER INSERT ON kopia_zapasowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE kopia_zapasowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 8. Dziennik zdarzeń — identyfikator opisywanego obiektu
-- =====================================================================
--
-- `dziennik_zdarzen` filtruje się dziś wyłącznie po NAZWIE encji
-- (`core.dziennik.wpisy(conn, encja)`), czyli po nazwie tabeli. Historii
-- JEDNEGO środka trwałego tak nie wyciągnie — a karta składnika na
-- ekranie 19 pokazuje właśnie ją.
--
-- Kolumna jest NULL-owalna, bo są zdarzenia BEZ pojedynczego obiektu:
-- zrzut kopii zapasowej, eksport, zamknięcie okresu. Wymaganie
-- identyfikatora od nich zmusiłoby wołających do wpisywania tam czegoś
-- na oko. Czytelnik (`wpisy_encji`) filtruje po równości, więc wiersze z
-- NULL-em po prostu do wyniku nie wchodzą — i tak ma być.
ALTER TABLE dziennik_zdarzen ADD COLUMN encja_id INTEGER;

CREATE INDEX IF NOT EXISTS idx_dziennik_zdarzen_encja_id
    ON dziennik_zdarzen (encja, encja_id);

-- Uzupełnienie wstecz TYLKO dla środka trwałego i TYLKO z pola `id`.
--
-- To nie jest zgadywanie: wszystkie trzy miejsca w programie, które
-- piszą do dziennika z `encja = 'srodek_trwaly'`
-- (`kpir/srodki_trwale.py`: przyjęcie, uzupełnienie danych JPK_ST,
-- zbycie), wkładają identyfikator składnika pod klucz `id` — i tylko
-- one. Wartość jest więc odczytywana, a nie wymyślana.
--
-- `json_extract` bierze wyłącznie liczbę całkowitą; wpis o innym
-- kształcie zostaje z NULL-em zamiast dostać wartość na siłę. Pozostałe
-- encje NIE są uzupełniane, bo ich wpisy używają różnych kluczy
-- ('kpir_wpis_id', 'dokument_id') i sklejenie ich jedną regułą
-- przypisałoby historię do niewłaściwego obiektu.
UPDATE dziennik_zdarzen
   SET encja_id = CAST(json_extract(COALESCE(dane_po, dane_przed), '$.id') AS INTEGER)
 WHERE encja = 'srodek_trwaly'
   AND encja_id IS NULL
   AND typeof(json_extract(COALESCE(dane_po, dane_przed), '$.id')) = 'integer';


-- =====================================================================
-- 9. Wpłata podatku uzgodniona z pozycją wyciągu (ekran Płatności)
-- =====================================================================
--
-- `wplata` (migracja 0013) i `wyciag_pozycja` (0007) nie wiedzą o sobie
-- nic. `bank/dopasowanie.py` dopasowuje wyłącznie faktury
-- (`faktura_sprzedazy_id`, `faktura_zakupu_id`), więc na pytanie "czy
-- zapłacony podatek widać na koncie" program nie umie odpowiedzieć i
-- ekran Płatności ma w polu "uzgodnionych w banku" napis
-- "niedostępne".
--
-- To nie jest kosmetyka. Wpłata wpisana ręcznie jest OŚWIADCZENIEM
-- właściciela, że zapłacił; pozycja wyciągu jest DOWODEM, że pieniądze
-- wyszły. Dopóki jedno nie wskazuje na drugie, program pokazuje kwotę
-- zapłaconą wyłącznie na słowo.
--
-- Oba pola są NULL-owalne, bo brak uzgodnienia jest stanem NORMALNYM,
-- a nie brakiem danych: wpłata zrobiona wczoraj nie ma jeszcze pozycji w
-- wyciągu, bo wyciągu za wczoraj jeszcze nie zaimportowano. Czytelnik
-- pokazuje wtedy "nieuzgodniona", nigdy "niezapłacona" — to dwie różne
-- rzeczy i pomylenie ich straszyłoby właściciela zaległością, której nie
-- ma.

ALTER TABLE wplata ADD COLUMN wyciag_pozycja_id INTEGER
    REFERENCES wyciag_pozycja (id);

-- Ta sama skala pewności co przy dopasowaniu faktur w 0007: `pewne`
-- znaczy "kwota i tytuł zgadzają się bez wątpliwości", `niepewne`
-- znaczy "kandydat do obejrzenia przez człowieka". NULL wolno wyłącznie
-- wtedy, gdy uzgodnienia w ogóle nie ma — pozycja wskazana bez podanej
-- pewności byłaby dopasowaniem o nieznanej wiarygodności, czyli
-- warunkiem niepotwierdzonym pokazanym jako spełniony.
--
-- `pewnosc_uzgodnienia IS NOT NULL` stoi tu WPROST, przed `IN (...)`, i
-- nie jest nadmiarowe: `NULL IN ('pewne', 'niepewne')` daje NULL, a nie
-- fałsz, więc bez tego członu cała alternatywa wychodziłaby NULL-em i
-- CHECK przepuszczałby wskazanie pozycji bez podanej pewności.
ALTER TABLE wplata ADD COLUMN pewnosc_uzgodnienia TEXT
    CHECK (
        (wyciag_pozycja_id IS NULL AND pewnosc_uzgodnienia IS NULL)
        OR (wyciag_pozycja_id IS NOT NULL
            AND pewnosc_uzgodnienia IS NOT NULL
            AND pewnosc_uzgodnienia IN ('pewne', 'niepewne'))
    );

-- JEDNA POZYCJA WYCIĄGU UZGADNIA NAJWYŻEJ JEDNĄ WPŁATĘ. Bez tego więzu
-- ten sam przelew do urzędu dałby się przypiąć do składki i do zaliczki
-- naraz, a obie pokazałyby się jako "widoczne na koncie" — czyli jedna
-- kwota zapłacona dwa razy w oczach programu.
--
-- Indeks częściowy, nie zwykły UNIQUE: wpłat nieuzgodnionych
-- (`wyciag_pozycja_id IS NULL`) jest wiele i w SQLite ich NULL-e i tak
-- by ze sobą nie kolidowały — ale poleganie na tej właściwości silnika
-- jest dokładnie tym błędem, który opisuje migracja 0025. Warunek mówi
-- to wprost.
CREATE UNIQUE INDEX IF NOT EXISTS uq_wplata_wyciag_pozycja
    ON wplata (wyciag_pozycja_id)
    WHERE wyciag_pozycja_id IS NOT NULL;


-- =====================================================================
-- 10. Dokument — poszerzenie słownika `encja_typ` o środek trwały
-- =====================================================================
--
-- Karta składnika (ekran 19) ma sekcję `Powiązane dokumenty`: faktura
-- zakupu, dokument OT, skan polisy. Wiązanie zapisuje już
-- `uslugi.dokumenty.powiaz_z_encja`, a odczyt dopisuje ta migracja
-- (`dokumenty.model.po_encji`). Blokował to CHECK z migracji 0019,
-- który przepuszczał wyłącznie trzy wartości i odrzucał
-- `'srodek_trwaly'` — czyli sekcja `Powiązane dokumenty` nie mogłaby
-- mieć ANI JEDNEGO wiersza, choćby cały kod był gotowy.
--
-- SQLite nie umie zmienić CHECK-a przez ALTER TABLE, więc tabela jest
-- przebudowywana. Zmiana jest wyłącznie POSZERZAJĄCA: żadna wartość,
-- która była dozwolona, nie przestaje być.
--
-- BEZ `PRAGMA foreign_keys = OFF`, choć tak radzi podręcznikowa
-- procedura dwunastu kroków. Wyłączenie więzów w środku migracji
-- zostawia je wyłączone na całym połączeniu, jeżeli cokolwiek dalej
-- padnie — a `core/db.py` włącza je świadomie przy każdym otwarciu.
-- Zamiast tego jedyny więz tej tabeli (samowskazanie
-- `poprzednia_wersja_id`) jest rozpięty na czas przenosin i zapięty z
-- powrotem:
--
--   1. przepisujemy wiersze BEZ `poprzednia_wersja_id` — wtedy kolejność
--      wstawiania nie ma znaczenia i nie trzeba zakładać, że korekta ma
--      zawsze wyższe `id` niż dokument korygowany;
--   2. dopiero potem odtwarzamy wskazania z tabeli starej, gdy wszystkie
--      wiersze docelowe już istnieją;
--   3. zerujemy wskazania w tabeli starej, żeby jej `DROP` nie odbił się
--      o własne samowskazania przy niejawnym `DELETE FROM`.
--
-- Straż (A) na początku pliku odmówiła już migracji, gdyby w tabeli
-- siedziało wskazanie na nieistniejący wiersz — więc krok 2 nie ma jak
-- zgubić ogniwa łańcucha wersji po cichu.

ALTER TABLE dokument RENAME TO _dokument_0026_stare;

CREATE TABLE dokument (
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
    -- Jedyna zmiana wobec 0019: dochodzi 'srodek_trwaly'.
    encja_typ TEXT CHECK (encja_typ IN (
        'faktura_sprzedazy', 'faktura_zakupu', 'wyciag_bankowy', 'srodek_trwaly'
    )),
    encja_id INTEGER,
    dodano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO dokument (
    id, rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
    kwota_brutto, hash_sha256, rozmiar_bajtow, sciezka, zrodlo, wersja,
    poprzednia_wersja_id, encja_typ, encja_id, dodano_ts, entity_id
)
SELECT
    id, rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
    kwota_brutto, hash_sha256, rozmiar_bajtow, sciezka, zrodlo, wersja,
    NULL, encja_typ, encja_id, dodano_ts, entity_id
  FROM _dokument_0026_stare;

UPDATE dokument
   SET poprzednia_wersja_id = (
        SELECT s.poprzednia_wersja_id
          FROM _dokument_0026_stare AS s
         WHERE s.id = dokument.id
       )
 WHERE EXISTS (
        SELECT 1 FROM _dokument_0026_stare AS s
         WHERE s.id = dokument.id AND s.poprzednia_wersja_id IS NOT NULL
       );

UPDATE _dokument_0026_stare SET poprzednia_wersja_id = NULL;

DROP TABLE _dokument_0026_stare;

-- Indeksy i wyzwalacz odtworzone jeden do jednego z migracji 0019 —
-- razem ze starą tabelą zniknęły wszystkie. Komentarze uzasadniające
-- każdy z nich (zwłaszcza to, dlaczego `nr_ksef` NIE jest UNIQUE) są
-- w 0019 i nie zmieniają się przez tę przebudowę.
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
