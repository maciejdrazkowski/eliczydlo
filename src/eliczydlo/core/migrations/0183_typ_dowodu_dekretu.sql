-- Typ dowodu przy dekrecie (UoR art. 20 ust. 2 i 3): z jakiego dokumentu
-- wziął się zapis. Dowody źródłowe to zewnętrzne obce, zewnętrzne własne
-- i wewnętrzne; dowody sporządzane przez jednostkę to zbiorcze, korygujące,
-- zastępcze i rozliczeniowe.
--
-- Kolumna zostaje NULL dla dekretów sprzed tej migracji i nie jest
-- uzupełniana. Program nie zgaduje, jaki dowód stał za dawnym zapisem, a
-- odmowa przy starych dekretach zablokowałaby księgi, które działały.
--
-- Dowód zastępczy wymaga uzasadnienia, bo wolno go wystawić tylko wtedy,
-- gdy uzasadniony jest brak zewnętrznych obcych dowodów źródłowych (art. 20
-- ust. 4). Dowód zbiorczy wymienia dowody źródłowe pojedynczo (art. 20 ust. 3
-- pkt 1), więc bez wykazu zapis nie ma podstawy. Oba warunki sprawdza
-- wyzwalacz przy wstawieniu, a kod programu odmawia wcześniej z komunikatem.
--
-- Pole zapisywane tylko przy wstawieniu: dekret zatwierdzony nie zmienia
-- dowodu, tak jak nie zmienia kwot.

BEGIN;

ALTER TABLE dekret ADD COLUMN typ_dowodu TEXT
    CHECK (typ_dowodu IS NULL OR typ_dowodu IN (
        'zewnetrzny_obcy', 'zewnetrzny_wlasny', 'wewnetrzny',
        'zbiorczy', 'zastepczy', 'rozliczeniowy', 'korygujacy'
    ));

ALTER TABLE dekret ADD COLUMN uzasadnienie_dowodu TEXT;

ALTER TABLE dekret ADD COLUMN wykaz_dowodow TEXT;

CREATE TRIGGER IF NOT EXISTS trg_dekret_dowod_zastepczy_uzasadniony
BEFORE INSERT ON dekret
WHEN NEW.typ_dowodu = 'zastepczy' AND TRIM(COALESCE(NEW.uzasadnienie_dowodu, '')) = ''
BEGIN
    SELECT RAISE(ABORT, 'Dowód zastępczy bez uzasadnienia (UoR art. 20 ust. 4). Podaj, dlaczego nie ma zewnętrznego obcego dowodu źródłowego.');
END;

CREATE TRIGGER IF NOT EXISTS trg_dekret_dowod_zbiorczy_wykaz
BEFORE INSERT ON dekret
WHEN NEW.typ_dowodu = 'zbiorczy' AND TRIM(COALESCE(NEW.wykaz_dowodow, '')) = ''
BEGIN
    SELECT RAISE(ABORT, 'Dowód zbiorczy bez wykazu dowodów źródłowych (UoR art. 20 ust. 3 pkt 1). Wymień dowody źródłowe pojedynczo.');
END;

COMMIT;
