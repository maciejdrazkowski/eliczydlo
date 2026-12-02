-- Migracja 0023: kwoty wyłączone z podstawy wymiaru składki zdrowotnej
-- (art. 81 ust. 2zd pkt 3 ustawy o świadczeniach opieki zdrowotnej
-- finansowanych ze środków publicznych, t.j. Dz.U. 2025 poz. 1461).
--
-- Przepis nakazuje: "Ilekroć w ust. 2, 2b-2c, 2d-2f, 2g i 2h-2zc jest
-- mowa o przychodach i kosztach ich uzyskania, nie uwzględnia się w tych
-- przychodach i kosztach ich uzyskania: [...] 3) przychodów, o których
-- mowa w art. 14 ust. 2 pkt 1 i 19 ustawy o podatku dochodowym od osób
-- fizycznych, oraz kosztów, o których mowa w art. 23 ust. 1 pkt 1 tej
-- ustawy". Czyli: przychód z odpłatnego zbycia składników majątku
-- (środki trwałe, WNiP, także składniki spoza ewidencji o wartości
-- powyżej 1 500 zł, oraz rzeczy ruchome wykupione po leasingu) NIE
-- wchodzi do podstawy składki, a odpowiadający mu koszt — wydatki na
-- nabycie pomniejszone o sumę dokonanych odpisów amortyzacyjnych, czyli
-- wartość niezamortyzowana — nie pomniejsza tej podstawy.
--
-- Wyłączenie jest OBLIGATORYJNE (przepis nie mówi "może"), obejmuje TAK
-- SAMO podstawę miesięczną (ust. 2c) jak i roczną (ust. 2, 2b), i
-- obowiązuje u podatnika liniowego do składek należnych za okresy od
-- 1 lutego 2025 r. (art. 2 ustawy z 6.12.2024, Dz.U. 2024 poz. 1915).
--
-- Osobno: art. 81 ust. 2ze pozwala ubezpieczonemu ŚWIADOMIE doliczyć
-- ten przychód do podstawy ROCZNEJ (i tylko rocznej), na oświadczenie w
-- dokumencie rozliczeniowym — blok XII ZUS DRA, pole 15 dla podatku
-- liniowego (Dz.U. 2026 poz. 518, zał. nr 16). To 
-- przy rozliczeniu rocznym, a nie stan księgi, więc w tabeli jej nie ma.
--
-- DLACZEGO OSOBNA TABELA, A NIE KOLUMNY W `kpir_wpis`.
--
-- Po pierwsze: to nie jest dana księgi. Podatkowa księga przychodów i
-- rozchodów ma kolumny wyznaczone rozporządzeniem (Dz.U. 2025 poz. 1299)
-- i nie ma wśród nich miejsca na "ile z tego nie liczy się do składki".
-- Wyłączenie jest faktem ubezpieczeniowym doczepionym do miesiąca, a nie
-- treścią zdarzenia gospodarczego.
--
-- Po drugie: kwota wyłączana nie zawsze siedzi w tym samym wierszu co
-- kwota wyłączająca. Sprzedaż środka trwałego udokumentowana fakturą
-- daje przychód w JEDNYM wierszu (faktura), a koszt — wartość
-- niezamortyzowaną — w DRUGIM (dowód wewnętrzny). Wiersza faktury nie
-- wolno po zaksięgowaniu zmieniać (zasada audytu z migracji 0003), więc
-- oznaczenie musiałoby i tak wylądować gdzie indziej. Bywa też przychód
-- bez żadnego kosztu (składnik w pełni zamortyzowany) — kolumny
-- zmusiłyby wtedy do dopisania do księgi wiersza z samymi zerami.
--
-- Po trzecie: kwota, nie znacznik. Odjęcie od podstawy całej kolumny 10
-- ("pozostałe przychody") byłoby drugim błędem — kolumna 10 mieści dużo
-- więcej niż zbycie majątku: odsetki, umorzone zobowiązania, otrzymane
-- kary umowne. Znacznik "ten wpis dotyczy zbycia" nie powiedziałby, ILE
-- z wpisu wyłączyć. Kwota mówi.
--
-- Pusta tabela znaczy "nic nie jest wyłączone" i taka jest prawda o
-- całej dotychczasowej księdze: żaden składnik majątku nie został
-- zbyty. To nie domniemanie — do migracji 0024 ewidencja środków
-- trwałych nie znała zbycia wcale.

CREATE TABLE IF NOT EXISTS wylaczenie_ze_skladki (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL,
    miesiac TEXT NOT NULL,               -- 'YYYY-MM', okres, którego dotyczy
    przychod TEXT NOT NULL DEFAULT '0',  -- Decimal w TEXT, jak w kpir_wpis
    koszt TEXT NOT NULL DEFAULT '0',
    podstawa_prawna TEXT NOT NULL,       -- np. 'art. 81 ust. 2zd pkt 3 u.ś.o.z.'
    opis TEXT NOT NULL,
    srodek_trwaly_id INTEGER REFERENCES srodek_trwaly (id),
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_wylaczenie_ze_skladki_miesiac
    ON wylaczenie_ze_skladki (miesiac);

CREATE INDEX IF NOT EXISTS idx_wylaczenie_ze_skladki_rok
    ON wylaczenie_ze_skladki (rok);

-- Znacznik podmiotu — ten sam mechanizm co migracja 0016 nałożyła na
-- dwadzieścia tabel biznesowych (koperta kontekstu). Nowa tabela
-- bez `entity_id` wypadłaby poza niego po cichu; test
-- `test_kazda_tabela_biznesowa_ma_znacznik_podmiotu` jest zapadką, która
-- tego pilnuje, i to on wskazał tę lukę.
ALTER TABLE wylaczenie_ze_skladki ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

CREATE TRIGGER IF NOT EXISTS trg_wylaczenie_ze_skladki_entity_id
AFTER INSERT ON wylaczenie_ze_skladki
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wylaczenie_ze_skladki
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
