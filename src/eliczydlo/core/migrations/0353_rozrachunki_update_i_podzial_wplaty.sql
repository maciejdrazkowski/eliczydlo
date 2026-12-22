-- Migracja 0353 (gałąź W53): wyzwalacze UPDATE dla rozliczeń rozrachunków.
--
-- Migracja 0034 pilnuje konta, kierunku i statusu dekretu zapisu rozliczającego tylko przy
-- INSERT. Ręczny UPDATE, który przepina istniejące rozliczenie na wpłatę z dekretu roboczego
-- albo z innego konta, przechodził bez odmowy. Te dwa wyzwalacze mają tę samą treść co
-- odpowiednie wyzwalacze INSERT z 0034, tylko dla kolumn, które mogą zmienić zapis rozliczający.

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_tylko_z_ksiag_update
BEFORE UPDATE OF zapis_id ON rozliczenie_rozrachunku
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

CREATE TRIGGER IF NOT EXISTS trg_rozliczenie_konto_i_kierunek_update
BEFORE UPDATE OF zapis_id, rozrachunek_id ON rozliczenie_rozrachunku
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

-- Podział wpłaty (C002#5): jedna pozycja wyciągu w złotych rozdzielona na kilka faktur sprzedaży, każda
-- z własną kwotą. Kwoty w groszach (liczba całkowita), bo pozycja trzyma Decimal jako TEXT. Równość sumy
-- z kwotą pozycji (brak reszty) pilnuje usługa `bank.dopasowanie.rozdziel_wplate`; trigger pilnuje tylko
-- tego, czego baza może pilnować: suma przydziałów nie przekracza kwoty pozycji.
CREATE TABLE IF NOT EXISTS wyciag_pozycja_przypisanie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
    faktura_sprzedazy_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (pozycja_id, faktura_sprzedazy_id)
);

CREATE INDEX IF NOT EXISTS idx_wyciag_pozycja_przypisanie_faktura
    ON wyciag_pozycja_przypisanie (faktura_sprzedazy_id);

-- Znacznik podmiotu jak w migracjach 0031 i 0034: wiersz zapisany bez `entity_id` dostaje go od podmiotu.
CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_przypisanie_entity_id
AFTER INSERT ON wyciag_pozycja_przypisanie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyciag_pozycja_przypisanie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_przypisanie_suma
BEFORE INSERT ON wyciag_pozycja_przypisanie
WHEN (SELECT COALESCE(SUM(kwota_grosze), 0) FROM wyciag_pozycja_przypisanie WHERE pozycja_id = NEW.pozycja_id)
   + NEW.kwota_grosze
   > (SELECT CAST(ROUND(ABS(CAST(kwota AS REAL)) * 100) AS INTEGER) FROM wyciag_pozycja WHERE id = NEW.pozycja_id)
BEGIN
    SELECT RAISE(ABORT, 'Przydziały wpłaty przekraczają jej kwotę na wyciągu.');
END;

-- Cofnięta para (uwaga 6 recenzji): trwały znacznik pary pozycja-faktura, którą właściciel cofnął. Automat
-- (`dopasuj_wszystkie`) nie przypisuje jej ponownie jako pewnej, tylko zostawia do przejrzenia. Ręczne zatwierdzenie tej
-- samej pary działa dalej. `faktura_id` nie ma FK, bo wskazuje faktury sprzedaży albo zakupu zależnie od `typ`.
CREATE TABLE IF NOT EXISTS wyciag_pozycja_cofnieta_para (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
    typ TEXT NOT NULL CHECK (typ IN ('sprzedaz', 'zakup')),
    faktura_id INTEGER NOT NULL,
    cofnieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (pozycja_id, typ, faktura_id)
);

-- Znacznik podmiotu jak przy `wyciag_pozycja_przypisanie` wyzej i w migracjach 0031 i 0034.
CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_cofnieta_para_entity_id
AFTER INSERT ON wyciag_pozycja_cofnieta_para
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyciag_pozycja_cofnieta_para
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Dekret wpłaty zapamiętany przy domknięciu (uwaga 22 recenzji). Jeden wiersz na (pozycja, rodzaj faktury, faktura):
-- rozdzielona wpłata ma wiersz na każdą fakturę. Po `ksiegi rozrachunki cofnij` domknięcie zdejmuje ten sam zapis
-- rozrachunkowy zamiast księgować wpłatę drugi raz. `dekret_roznicy_id` to różnica kursowa z tej samej zapłaty.
CREATE TABLE IF NOT EXISTS wyciag_pozycja_dekret_wplaty (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
    typ TEXT NOT NULL CHECK (typ IN ('sprzedaz', 'zakup')),
    faktura_id INTEGER NOT NULL,
    rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
    zapis_rozrachunkowy_id INTEGER NOT NULL REFERENCES zapis (id),
    dekret_id INTEGER NOT NULL REFERENCES dekret (id),
    dekret_roznicy_id INTEGER REFERENCES dekret (id),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (pozycja_id, typ, faktura_id)
);

-- Znacznik podmiotu jak w `wyciag_pozycja_przypisanie` i `wyciag_pozycja_cofnieta_para`. Wyzwalacz jest PRZED
-- wypełnieniem wsteczym poniżej, żeby wiersze wstawione z rozliczeń dostały `entity_id`.
CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_dekret_wplaty_entity_id
AFTER INSERT ON wyciag_pozycja_dekret_wplaty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyciag_pozycja_dekret_wplaty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Istniejące domknięcia (wyciąg dopasowany do faktury, rozliczenie z wyciągu) dostają powiązanie od razu, inaczej
-- ich `cofnij` i ponowne domknięcie zaksięgowałyby wpłatę drugi raz. Bierze się najwcześniejsze rozliczenie pozycji.
-- Różnica kursowa dawnego domknięcia walutowego (zakup w walucie obcej, zapłata z rachunku w złotych) to dekret
-- o opisie "Różnica kursowa przy zapłacie: <opis pozycji>" i dacie waluty pozycji. Wskazujemy go tylko wtedy, gdy
-- pasuje dokładnie jeden dekret; przy większej liczbie zostaje NULL, czyli blokada czynnej różnicy nie zadziała.
INSERT OR IGNORE INTO wyciag_pozycja_dekret_wplaty
    (pozycja_id, typ, faktura_id, rozrachunek_id, zapis_rozrachunkowy_id, dekret_id, dekret_roznicy_id, kwota_grosze)
SELECT w.id,
       CASE WHEN w.faktura_sprzedazy_id IS NOT NULL THEN 'sprzedaz' ELSE 'zakup' END,
       COALESCE(w.faktura_sprzedazy_id, w.faktura_zakupu_id),
       rr.rozrachunek_id, rr.zapis_id, z.dekret_id,
       CASE WHEN w.faktura_zakupu_id IS NOT NULL
             AND (SELECT fz.waluta FROM faktura_zakupu AS fz WHERE fz.id = w.faktura_zakupu_id) <> 'PLN'
            THEN (SELECT CASE WHEN COUNT(*) = 1 THEN MIN(dr.id) END
                    FROM dekret AS dr
                   WHERE dr.storno_do_dekretu_id IS NULL
                     AND dr.data_zaksiegowania = w.data_waluty
                     AND dr.opis = TRIM('Różnica kursowa przy zapłacie: ' || COALESCE(w.opis, '')))
       END,
       rr.kwota_grosze
  FROM rozliczenie_rozrachunku AS rr
  JOIN wyciag_pozycja AS w ON w.id = rr.wyciag_pozycja_id
  JOIN zapis AS z ON z.id = rr.zapis_id
 WHERE (w.faktura_sprzedazy_id IS NOT NULL OR w.faktura_zakupu_id IS NOT NULL)
   AND z.dekret_id IS NOT NULL
 ORDER BY rr.id;
