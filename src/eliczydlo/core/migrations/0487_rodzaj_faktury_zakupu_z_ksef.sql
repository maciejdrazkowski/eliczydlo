-- Migracja 0487: rodzaj faktury zakupu z KSeF w pisowni programu.
--
-- KSeF podaje rodzaj faktury tak, jak schemat API (Vat, Kor, Zal, Roz, Upr, KorZal, KorRoz), a program porównuje
-- z VAT, KOR, ZAL, KOR_ZAL, KOR_ROZ. Przez tę rozbieżność korekta zakupu trafiała do KPiR jak zwykły zakup, a zaliczka
-- spółki szła w koszt. Wiersze zapisane przed poprawką dostają pisownię programu. Przed zmianą zapisujemy ślad w
-- dzienniku z poprzednią wartością, bo część tych wierszy już była zaksięgowana i trzeba je znaleźć.
--
-- Wpis dostaje tylko wiersz, którego rodzaj się zmienia. Faktury Vat były księgowane poprawnie, więc ich nie zapisujemy.
-- Wiersze z rodzajem NULL, PEF i RR zostają bez zmian: ich rodzaju program nie czyta z tej kolumny.
--
-- Dekret w śladzie to dekret zrobiony poleceniem zakupu (opis `Faktura zakupu NUMER`). Dekret ręczny, który dla KOR_ZAL
-- jest poprawny, dostaje NULL, a kontrola rozliczenia go nie zgłasza.

INSERT INTO dziennik_zdarzen (operacja, encja, encja_id, dane_przed, dane_po, source)
SELECT 'ksef_rodzaj_poprawiony', 'faktura_zakupu', f.id,
       json_object('rodzaj_faktury', f.rodzaj_faktury),
       json_object('rodzaj_faktury', CASE f.rodzaj_faktury WHEN 'Kor' THEN 'KOR' WHEN 'Zal' THEN 'ZAL' WHEN 'Roz' THEN 'ROZ' WHEN 'Upr' THEN 'UPR' WHEN 'KorZal' THEN 'KOR_ZAL' WHEN 'KorRoz' THEN 'KOR_ROZ' END,
                   'nr_ksef', f.nr_ksef,
                   'kpir_wpis_id', (SELECT MAX(w.id) FROM kpir_wpis AS w WHERE w.zrodlo_typ = 'faktura_zakupu' AND w.zrodlo_id = f.id),
                   'dekret_id', (SELECT MAX(d.id) FROM dekret AS d JOIN dokument AS k ON k.id = d.dokument_id WHERE k.encja_typ = 'faktura_zakupu' AND k.encja_id = f.id AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL AND d.opis = 'Faktura zakupu ' || f.numer_faktury)),
       'migracja-0487'
  FROM faktura_zakupu AS f
 WHERE f.zrodlo = 'ksef' AND f.rodzaj_faktury IN ('Kor', 'Zal', 'Roz', 'Upr', 'KorZal', 'KorRoz');

UPDATE faktura_zakupu
   SET rodzaj_faktury = CASE rodzaj_faktury WHEN 'Vat' THEN 'VAT' WHEN 'Kor' THEN 'KOR' WHEN 'Zal' THEN 'ZAL' WHEN 'Roz' THEN 'ROZ' WHEN 'Upr' THEN 'UPR' WHEN 'KorZal' THEN 'KOR_ZAL' WHEN 'KorRoz' THEN 'KOR_ROZ' END
 WHERE zrodlo = 'ksef' AND rodzaj_faktury IN ('Vat', 'Kor', 'Zal', 'Roz', 'Upr', 'KorZal', 'KorRoz');
