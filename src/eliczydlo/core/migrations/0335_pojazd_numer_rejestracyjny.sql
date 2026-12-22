-- Migracja 0335: numer rejestracyjny albo VIN pojazdu przy wpisie z art. 86a.
--
-- Termin VAT-26 (art. 86a ust. 12) przysługuje pojazdowi, a nie fakturze. Wiersz `rejestr_vat_pojazd` ma PK
-- po fakturze zakupu, więc bez identyfikatora pojazdu dwa wydatki na to samo auto dawały dwa terminy. Numer
-- zapisuje się przy wpisie, a terminarz liczy jeden termin na numer (pierwszy wydatek).
--
-- Wiersze sprzed tej migracji nie mają numeru, którego program nie zna. Dostają etykietę z numerem faktury,
-- więc każdy zostaje osobnym pojazdem, tak jak było. Nie zgadujemy, który stary wiersz to ten sam samochód.

BEGIN;

ALTER TABLE rejestr_vat_pojazd ADD COLUMN numer_pojazdu TEXT NOT NULL DEFAULT '';

UPDATE rejestr_vat_pojazd
   SET numer_pojazdu = 'brak:' || faktura_zakupu_id
 WHERE numer_pojazdu = '';

-- Podstawa pełnego odliczenia przy zmianie pojazdu z 50 % na 100 % (art. 86a ust. 4 pkt 1 i ust. 5 ustawy o VAT).
-- NULL dotyczy zmian, które nie są pełnym odliczeniem z pojazdu (inne prawo, środki trwałe).
ALTER TABLE rejestr_vat_zmiana_przeznaczenia ADD COLUMN podstawa_pelnego TEXT
    CHECK (podstawa_pelnego IS NULL OR podstawa_pelnego IN ('ewidencja', 'konstrukcja', 'przewoz10', 'odprzedaz'));

-- Rodzaj wiersza pojazdu: `nabycie` to zakup pojazdu (zmiana wykorzystania daje korektę z art. 90b i jej K_44),
-- `wydatek` to koszt na pojazd, np. paliwo (odliczenie z wejścia, bez korekty). Wiersze sprzed tej migracji
-- były wpisywane jako pojazd, czyli jako nabycie, i tak zostają.
ALTER TABLE rejestr_vat_pojazd ADD COLUMN rodzaj_wiersza TEXT NOT NULL DEFAULT 'nabycie'
    CHECK (rodzaj_wiersza IN ('nabycie', 'wydatek'));

-- Dzień złożenia aktualizacji VAT-26 przy zmianie na pełne z ewidencją (art. 86a ust. 14 ustawy o VAT).
-- Spóźniona informacja odsuwa skutek zmiany do pierwszego dnia miesiąca złożenia (ust. 13). NULL dla innych zmian.
ALTER TABLE rejestr_vat_zmiana_przeznaczenia ADD COLUMN data_zlozenia_vat26 TEXT
    CHECK (data_zlozenia_vat26 IS NULL OR date(data_zlozenia_vat26) IS data_zlozenia_vat26);

-- Flaga środka zakupu bez wiersza rejestru VAT: nieczynny (jego VAT idzie w VAT-9M) albo usługa zwolniona
-- u usługodawcy (art. 17 ust. 1k ustawy o VAT). Skrzynka i przyjęcie środka czytają ją z faktury, bo wiersza
-- rejestru tu nie ma. Dla pozostałych faktur 0.
ALTER TABLE faktura_zakupu ADD COLUMN srodek_trwaly_bez_rejestru INTEGER NOT NULL DEFAULT 0
    CHECK (srodek_trwaly_bez_rejestru IN (0, 1));

COMMIT;
