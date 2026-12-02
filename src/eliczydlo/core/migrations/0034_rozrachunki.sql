-- Migracja 0034: rozrachunki — rozliczanie częściowe, wiekowanie i
-- powiązanie pozycji wyciągu bankowego z rozrachunkiem.
--
--
-- DLACZEGO TA MIGRACJA W OGÓLE ISTNIEJE
--
-- Macierz wymienia dla dwa pliki Pythona i ani jednej
-- migracji. To nie jest niedopatrzenie macierzy ani samowola tej
-- zmiany — to miejsce, w którym pomiar pokazał, że bez tabeli się nie
-- da, i powód warto zapisać, żeby nikt nie próbował tego później
-- „uprościć".
--
-- Rozrachunek dałoby się bowiem policzyć CAŁKOWICIE z dziennika, bez
-- ani jednej nowej tabeli: saldo konta analitycznego `200.<NIP>` JEST
-- kwotą, której ten kontrahent nie zapłacił. Tak liczony rozrachunek
-- odpowiada jednak wyłącznie na pytanie „ile razem", a ta zmiana ma
-- odpowiedzieć na dwa inne:
--
--   * ROZLICZANIE CZĘŚCIOWE — przy trzech fakturach i dwóch wpłatach
--     saldo konta jest jedną liczbą, a pytanie brzmi, KTÓRA faktura
--     jest jeszcze otwarta. Dziennik tego nie wie i wiedzieć nie może:
--     wpłata nie niesie w sobie informacji, czego dotyczy. To jest
--     decyzja człowieka albo dopasowania bankowego, więc musi zostać
--     ZAPISANA.
--   * WIEKOWANIE — wymaga TERMINU PŁATNOŚCI, a termin nie jest faktem
--     księgowym. Dekret zna datę operacji i datę zaksięgowania; dnia,
--     na który umówiono się o zapłatę, nie zna ani on, ani plan kont.
--
-- Obie tabele niżej trzymają WYŁĄCZNIE te fakty, których dziennik nie
-- ma. Kwota rozrachunku, jego strona, konto, kontrahent i data operacji
-- NIE są tu powielone — czyta się je z `zapis` i `dekret` przez klucz
-- obcy. To ta sama zasada, którą księga główna realizuje jako widok nad
-- dziennikiem: druga kopia kwoty rozjeżdża się przy
-- pierwszym stornie.
--
--
-- DLACZEGO `rozliczenie_rozrachunku.kwota_grosze` MA `CHECK (> 0)`,
-- CHOĆ W `zapis` TAKI `CHECK` BYŁBY BŁĘDEM
--
-- Migracja 0033 zapisała wprost, że `CHECK (kwota_grosze > 0)` w tabeli
-- `zapis` byłby błędem, bo storno czerwone wpisuje kwoty ujemne. Tu jest
-- odwrotnie i różnica jest rzeczowa, nie stylistyczna: `zapis.kwota_
-- grosze` to KWOTA KSIĘGOWANA, która ma znak i stronę, a
-- `rozliczenie_rozrachunku.kwota_grosze` to ILE Z ROZRACHUNKU ZDJĘTO —
-- wielkość zawsze dodatnia, bo kierunek zdejmowania wynika ze stron obu
-- zapisów, nie ze znaku tej liczby.
--
-- Rozliczenie „na minus" nie jest korektą, tylko drugim sposobem
-- zapisania tej samej rzeczy — a dwa sposoby znaczą, że suma rozliczeń
-- przestaje odpowiadać na pytanie „ile zdjęto". Korektę błędnego
-- powiązania robi się USUNIĘCIEM wiersza rozliczenia, i to jest
-- dozwolone: rozliczenie jest POWIĄZANIEM, a nie zapisem w księgach.
-- Zapisy pozostają nietknięte i nieusuwalne (migracja 0033); zmiana
-- powiązania nie zmienia ani obrotów, ani sald, ani bilansu — zmienia
-- wyłącznie odpowiedź na pytanie, która faktura jest jeszcze otwarta.
--
--
-- CZEGO TA MIGRACJA CELOWO NIE ROBI
--
--   * Nie dokłada ANI JEDNEJ kolumny do `wyciag_pozycja`. Powiązanie z
--     bankiem mieszka po stronie ksiąg (`rozliczenie_rozrachunku.
--     wyciag_pozycja_id`), dokładnie tak, jak migracja 0031 dołożyła
--     `wyciag_pozycja_bez_dopasowania` zamiast kolumny w tabeli banku.
--     Reguła 6 architektury zabrania `bank/**` pisania do faktur; ta
--     migracja pilnuje tej samej granicy z drugiej strony — moduł
--     `bank/**` nie musi wiedzieć, że księgi istnieją.
--   * Nie zakłada rozrachunków ROZRACHUNKOWYCH z tytułu podatków
--     (konta 221, 222, 224) jako osobnego bytu. Ich saldo czyta się z
--     księgi głównej; kontrahentem jest urząd, więc analityka po NIP-ie
--     i wiekowanie nie mają tam desygnatu.
--   * Nie automatyzuje domknięcia rozrachunku po dopasowaniu bankowym.
--     Most „faktura -> dekret" jest przedmiotem osobnej zmiany o dekretacji, a bez
--     niego automat musiałby zgadywać, który dekret opisuje którą
--     fakturę. Ta migracja dowozi MIEJSCE na to powiązanie i odmowę
--     powiązania niespójnego; wypełnia je człowiek albo późniejsza
--     zmiana.


-- =====================================================================
-- 1. ROZRACHUNEK — pozycja rozrachunkowa otwarta jednym zapisem
-- =====================================================================
--
-- Tożsamością rozrachunku JEST zapis, który go otworzył, i dlatego
-- `zapis_id` jest `UNIQUE`: jeden zapis na koncie rozrachunkowym to
-- jedna należność albo jedno zobowiązanie. Dwa rozrachunki na tym samym
-- zapisie znaczyłyby, że ta sama kwota jest winna dwa razy.
--
-- RODZAJU (należność / zobowiązanie) TU NIE MA i to jest celowe:
-- wynika on ze strony zapisu otwierającego (`Wn` na koncie
-- rozrachunkowym = należność, `Ma` = zobowiązanie), więc kolumna
-- powielałaby fakt, który stoi obok — i dałaby się z nim rozjechać.
-- Tak samo NIP kontrahenta: jest analityką numeru konta
-- (`200.1122003017`), a nie osobnym polem.
CREATE TABLE IF NOT EXISTS rozrachunek (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    zapis_id INTEGER NOT NULL REFERENCES zapis (id),

    -- Termin płatności: jedyny fakt tej tabeli, którego dziennik nie
    -- zna. Bez niego nie ma wiekowania, bo „po terminie" nie ma miary.
    termin TEXT NOT NULL,                   -- 'YYYY-MM-DD'

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (zapis_id)
);

CREATE INDEX IF NOT EXISTS idx_rozrachunek_termin ON rozrachunek (termin);

-- Rozrachunek otwiera się WYŁĄCZNIE na koncie analitycznym zespołu 2.
--
-- Dwa warunki, obydwa istotne. Zespół 2, bo tylko tam mieszkają
-- rozrachunki — rozrachunek na koncie kosztowym
-- albo na rachunku bankowym jest pomyłką dekretacji, nie sytuacją.
-- Analityka (kropka w numerze), bo rozrachunek bez wskazania KONTRAHENTA
-- nie da się ani rozliczyć, ani zawiekować: numer analityczny jest
-- jedynym miejscem, w którym w tym modelu stoi NIP dłużnika.
CREATE TRIGGER IF NOT EXISTS trg_rozrachunek_tylko_konto_rozrachunkowe
BEFORE INSERT ON rozrachunek
WHEN NOT EXISTS (
    SELECT 1
      FROM zapis AS z
      JOIN konto AS k ON k.numer = z.konto_numer
     WHERE z.id = NEW.zapis_id
       AND k.zespol = 2
       AND INSTR(z.konto_numer, '.') > 0
)
BEGIN
    SELECT RAISE(ABORT,
        'Rozrachunek otwiera się wyłącznie na koncie analitycznym zespołu 2 (np. „200.1122003017”). Konto syntetyczne bez analityki nie wskazuje kontrahenta, a konto spoza zespołu 2 nie jest kontem rozrachunkowym — w obu wypadkach nie ma czego ani rozliczyć, ani zawiekować.');
END;

-- Rozrachunek na zapisie z dekretu ROBOCZEGO byłby należnością, której
-- księgi jeszcze nie widzą: dekret roboczy wolno mieć niezbilansowany,
-- wolno go poprawić i wolno skasować razem z zapisami. Wiekowanie
-- liczyłoby wtedy dni po terminie dla kwoty, która może nigdy nie
-- powstać.
CREATE TRIGGER IF NOT EXISTS trg_rozrachunek_tylko_z_ksiag
BEFORE INSERT ON rozrachunek
WHEN NOT EXISTS (
    SELECT 1
      FROM zapis AS z
      JOIN dekret AS d ON d.id = z.dekret_id
     WHERE z.id = NEW.zapis_id
       AND d.status IN ('zatwierdzony', 'stornowany')
)
BEGIN
    SELECT RAISE(ABORT,
        'Rozrachunek otwiera się wyłącznie na zapisie z dekretu ZATWIERDZONEGO. Dekret roboczy wolno poprawić i skasować, więc rozrachunek na nim byłby należnością, której księgi jeszcze nie widzą.');
END;

-- Termin płatności wcześniejszy niż data operacji znaczy dług wymagalny
-- zanim powstał. Przy zapłacie z góry termin RÓWNA SIĘ dacie operacji
-- (dokument zaliczkowy nosi datę otrzymania wpłaty), więc granicą jest
-- „nie wcześniej", a nie „później".
CREATE TRIGGER IF NOT EXISTS trg_rozrachunek_termin_nie_przed_operacja
BEFORE INSERT ON rozrachunek
WHEN EXISTS (
    SELECT 1
      FROM zapis AS z
      JOIN dekret AS d ON d.id = z.dekret_id
     WHERE z.id = NEW.zapis_id
       AND NEW.termin < d.data_operacji
)
BEGIN
    SELECT RAISE(ABORT,
        'Termin płatności rozrachunku jest wcześniejszy niż data operacji — dług byłby wymagalny, zanim powstał. Przy zapłacie z góry termin równa się dacie operacji; wcześniejszy jest pomyłką wpisu, a wiekowanie policzyłoby z niego dni po terminie, których nie było.');
END;

CREATE TRIGGER IF NOT EXISTS trg_rozrachunek_entity_id
AFTER INSERT ON rozrachunek
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rozrachunek
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;


-- =====================================================================
-- 2. ROZLICZENIE ROZRACHUNKU — ile którego rozrachunku zdjął który zapis
-- =====================================================================
--
-- Jedna wpłata wolno rozdzielić na kilka rozrachunków, a jeden
-- rozrachunek wolno domknąć kilkoma wpłatami — dlatego to jest tabela
-- powiązań z własną kwotą, a nie kolumna po którejkolwiek ze stron.
-- Rozliczenie CZĘŚCIOWE nie jest w tym modelu przypadkiem szczególnym:
-- pełne rozliczenie to takie, którego suma zeszła się z kwotą zapisu
-- otwierającego, i tyle je odróżnia.
--
-- `wyciag_pozycja_id` jest DOWODEM zapłaty, nie jej warunkiem. NULL
-- znaczy rozliczenie bez pozycji wyciągu — kompensata, wpłata gotówkowa,
-- storno — czyli stan prawdziwy i częsty, a nie brak danych.
CREATE TABLE IF NOT EXISTS rozliczenie_rozrachunku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
    zapis_id INTEGER NOT NULL REFERENCES zapis (id),

    -- ZAWSZE DODATNIA — uzasadnienie w nagłówku pliku. To NIE jest
    -- kwota księgowana, tylko wielkość zdjęta z rozrachunku.
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),

    wyciag_pozycja_id INTEGER REFERENCES wyciag_pozycja (id),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    -- Dwa wiersze wiążące ten sam zapis z tym samym rozrachunkiem
    -- znaczyłyby dwie różne odpowiedzi na pytanie „ile ta wpłata zdjęła
    -- z tej faktury". Rozliczenie w dwóch ratach z tego samego zapisu
    -- jest jedną kwotą, nie dwoma wierszami.
    UNIQUE (rozrachunek_id, zapis_id)
);

CREATE INDEX IF NOT EXISTS idx_rozliczenie_rozrachunek
    ON rozliczenie_rozrachunku (rozrachunek_id);
CREATE INDEX IF NOT EXISTS idx_rozliczenie_zapis
    ON rozliczenie_rozrachunku (zapis_id);
CREATE INDEX IF NOT EXISTS idx_rozliczenie_wyciag
    ON rozliczenie_rozrachunku (wyciag_pozycja_id);

-- Zapis rozliczający musi stać na TYM SAMYM koncie i działać w
-- PRZECIWNYM kierunku niż zapis otwierający.
--
-- „Przeciwny kierunek" jest tu policzony tym samym wyrażeniem, którym
-- migracja 0033 liczy równość Wn = Ma: `Wn` na plus, `Ma` na minus.
-- Porównanie samych stron ('Wn' kontra 'Ma') NIE WYSTARCZY, bo storno
-- czerwone zdejmuje należność kwotą UJEMNĄ po TEJ SAMEJ stronie —
-- i to jest rozliczenie w pełni prawidłowe. Iloczyn obu wkładów mniejszy
-- od zera łapie oba przypadki naraz i nie łapie żadnego fałszywie.
CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_konto_i_kierunek
BEFORE INSERT ON rozliczenie_rozrachunku
WHEN NOT EXISTS (
    SELECT 1
      FROM rozrachunek AS r
      JOIN zapis AS zo ON zo.id = r.zapis_id
      JOIN zapis AS zz ON zz.id = NEW.zapis_id
     WHERE r.id = NEW.rozrachunek_id
       AND zz.konto_numer = zo.konto_numer
       AND (CASE zo.strona WHEN 'Wn' THEN zo.kwota_grosze ELSE -zo.kwota_grosze END)
         * (CASE zz.strona WHEN 'Wn' THEN zz.kwota_grosze ELSE -zz.kwota_grosze END) < 0
)
BEGIN
    SELECT RAISE(ABORT,
        'Zapis rozliczający musi stać na tym samym koncie rozrachunkowym co zapis otwierający i działać w przeciwnym kierunku (wpłata po drugiej stronie albo storno czerwone po tej samej). Zapis z innego konta albo działający w tę samą stronę nie zdejmuje długu, tylko go podwaja.');
END;

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_tylko_z_ksiag
BEFORE INSERT ON rozliczenie_rozrachunku
WHEN NOT EXISTS (
    SELECT 1
      FROM zapis AS z
      JOIN dekret AS d ON d.id = z.dekret_id
     WHERE z.id = NEW.zapis_id
       AND d.status IN ('zatwierdzony', 'stornowany')
)
BEGIN
    SELECT RAISE(ABORT,
        'Rozrachunek rozlicza się wyłącznie zapisem z dekretu ZATWIERDZONEGO. Wpłata zaksięgowana dekretem roboczym jeszcze nie weszła do ksiąg, więc nie może niczego z nich zdjąć.');
END;

-- =====================================================================
-- 3. DWIE NIERÓWNOŚCI, NA KTÓRYCH STOI CAŁA WIARYGODNOŚĆ ROZRACHUNKÓW
-- =====================================================================
--
-- Suma rozliczeń NIE MOŻE przekroczyć ani kwoty rozrachunku, ani kwoty
-- zapisu, który rozlicza. Obie nierówności są potrzebne osobno i żadna
-- nie wynika z drugiej:
--
--   * bez pierwszej faktura na 1 230,00 dałaby się „rozliczyć" na
--     2 000,00 i pokazałaby ujemne pozostało — czyli dług, który
--     wierzyciel jest winien dłużnikowi;
--   * bez drugiej jedna wpłata 1 230,00 domknęłaby trzy różne faktury
--     po 1 230,00 każda, a suma otwartych rozrachunków przestałaby się
--     zgadzać z saldem konta.
--
-- To jest dla rozrachunków ten sam poziom kontroli, co Wn = Ma dla
-- dekretu: blokada w SCHEMACIE, obowiązująca także ręczny SQL i kod
-- dopisany za rok. Kod (`eliczydlo/ksiegi/rozrachunki.py`) sprawdza to
-- samo drugi raz, po swojej stronie, i odmawia komunikatem, który mówi,
-- ILE brakuje — wyzwalacz tego nie umie i nie ma umieć.
--
-- Kwoty porównywane są przez `ABS`, bo `rozliczenie.kwota_grosze` jest
-- wielkością zdjętą (zawsze dodatnią), a `zapis.kwota_grosze` niesie
-- znak storna. Wielkość długu to wartość bezwzględna kwoty zapisu
-- niezależnie od strony.
CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_nie_ponad_rozrachunek_insert
BEFORE INSERT ON rozliczenie_rozrachunku
WHEN (
        SELECT COALESCE(SUM(kwota_grosze), 0)
          FROM rozliczenie_rozrachunku
         WHERE rozrachunek_id = NEW.rozrachunek_id
     ) + NEW.kwota_grosze > (
        SELECT ABS(z.kwota_grosze)
          FROM rozrachunek AS r
          JOIN zapis AS z ON z.id = r.zapis_id
         WHERE r.id = NEW.rozrachunek_id
     )
BEGIN
    SELECT RAISE(ABORT,
        'Suma rozliczeń przekroczyłaby kwotę rozrachunku. Rozrachunek rozliczony ponad swoją kwotę pokazałby ujemne „pozostało” — czyli dług, który wierzyciel jest winien dłużnikowi. Nadwyżkę wpłaty księguje się jako osobny rozrachunek (nadpłata), a nie dopisuje do zamkniętego.');
END;

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_nie_ponad_rozrachunek_update
BEFORE UPDATE OF kwota_grosze, rozrachunek_id ON rozliczenie_rozrachunku
WHEN (
        SELECT COALESCE(SUM(kwota_grosze), 0)
          FROM rozliczenie_rozrachunku
         WHERE rozrachunek_id = NEW.rozrachunek_id
           AND id <> OLD.id
     ) + NEW.kwota_grosze > (
        SELECT ABS(z.kwota_grosze)
          FROM rozrachunek AS r
          JOIN zapis AS z ON z.id = r.zapis_id
         WHERE r.id = NEW.rozrachunek_id
     )
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniona kwota rozliczenia przekroczyłaby kwotę rozrachunku.');
END;

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_nie_ponad_zapis_insert
BEFORE INSERT ON rozliczenie_rozrachunku
WHEN (
        SELECT COALESCE(SUM(kwota_grosze), 0)
          FROM rozliczenie_rozrachunku
         WHERE zapis_id = NEW.zapis_id
     ) + NEW.kwota_grosze > (
        SELECT ABS(kwota_grosze) FROM zapis WHERE id = NEW.zapis_id
     )
BEGIN
    SELECT RAISE(ABORT,
        'Ten zapis rozliczyłby więcej, niż sam wynosi. Jedna wpłata nie domyka trzech faktur po tyle samo każda — gdyby domykała, suma otwartych rozrachunków przestałaby się zgadzać z saldem konta rozrachunkowego, a to zestawienie jest jedyną kontrolą rozrachunków.');
END;

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_nie_ponad_zapis_update
BEFORE UPDATE OF kwota_grosze, zapis_id ON rozliczenie_rozrachunku
WHEN (
        SELECT COALESCE(SUM(kwota_grosze), 0)
          FROM rozliczenie_rozrachunku
         WHERE zapis_id = NEW.zapis_id
           AND id <> OLD.id
     ) + NEW.kwota_grosze > (
        SELECT ABS(kwota_grosze) FROM zapis WHERE id = NEW.zapis_id
     )
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniona kwota rozliczenia sprawiłaby, że zapis rozlicza więcej, niż sam wynosi.');
END;

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_entity_id
AFTER INSERT ON rozliczenie_rozrachunku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rozliczenie_rozrachunku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
