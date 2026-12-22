-- Migracja 0343: rodzaj umowy i punkt zwolnienia z art. 21 ust. 1 pkt 152–154 zapisane na pozycji listy
-- w chwili naliczenia.
--
-- PIT-11 i PIT-8AR czytały rodzaj umowy z bieżącej karty i punkt 152–154 z bieżącego oświadczenia. Po
-- zatwierdzeniu listy zmiana karty zmieniała więc deklarację za miniony rok. Od tej migracji zapis pozycji
-- (`place.lista.wstaw_pozycje`) wpisuje oba pola, a odczyty biorą je stąd.
--
-- Pozycje sprzed migracji dostają NULL w `rodzaj_umowy` i nie dostają wartości zgadniętej z karty: PIT-11
-- i PIT-8AR za rok z taką pozycją odmawiają z komunikatem. NULL w `rodzaj_152_154` znaczy brak zwolnienia
-- z pkt 152–154 w chwili naliczenia.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN rodzaj_umowy TEXT
    CHECK (rodzaj_umowy IS NULL OR rodzaj_umowy IN ('umowa_o_prace', 'umowa_zlecenia', 'powolanie', 'umowa_o_dzielo'));

ALTER TABLE pozycja_listy_plac ADD COLUMN rodzaj_152_154 TEXT
    CHECK (rodzaj_152_154 IS NULL OR rodzaj_152_154 IN ('powrot_152', 'rodzina_153', 'emeryt_154'));

-- Brutto z praw autorskich pozycji (PIT-11 P_34 w wierszu 1). Pozycje sprzed migracji nie mają rodzaju umowy,
-- więc PIT-11 i tak je odrzuca; 0 w nich nie jest zgadywaniem.
ALTER TABLE pozycja_listy_plac ADD COLUMN autorskie TEXT NOT NULL DEFAULT '0'
    CHECK (autorskie GLOB '[0-9]*');

-- Rejestr VAT sprzedaży: `oss_procedura` = 1, gdy cała faktura idzie w procedurze OSS w kraju konsumenta
-- (§ 10 ust. 1 pkt 3 rozporządzenia): wiersz nie ma kwot K i jest poza JPK. `wsto_ee` = 1, gdy WSTO/TBE zostaje
-- w ewidencji po polskiej stawce (oznaczenie procedury WSTO_EE, § 10 ust. 4 pkt 2a). Wiersze sprzed migracji mają 0.
ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN oss_procedura INTEGER NOT NULL DEFAULT 0
    CHECK (oss_procedura IN (0, 1));

ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN wsto_ee INTEGER NOT NULL DEFAULT 0
    CHECK (wsto_ee IN (0, 1));

-- Data zakończenia identyfikacji w OSS: pierwszy dzień bez rejestracji (sprzedaż tego dnia idzie poza procedurą).
-- NULL znaczy, że identyfikacja trwa. Rejestracja sprzed migracji ma NULL.
ALTER TABLE oss_rejestracja ADD COLUMN data_zakonczenia TEXT
    CHECK (data_zakonczenia IS NULL OR date(data_zakonczenia) IS data_zakonczenia);

COMMIT;
