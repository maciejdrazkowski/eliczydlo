-- Migracja 0024: zbycie składnika majątku w ewidencji środków trwałych.
--
-- Ewidencja znała dotąd wyłącznie przyjęcie i amortyzację. Środka nie
-- dało się zbyć: nie było gdzie zapisać daty, dokumentu ani tego, że
-- amortyzacja ma się skończyć. Skutkiem był plan odpisów biegnący dalej
-- po sprzedaży i brak jakiegokolwiek śladu, że składnik wyszedł z firmy.
--
-- `data_zbycia` niesie regułę czasową art. 22h ust. 1 pkt 1 ustawy o PIT
-- (t.j. Dz.U. 2026 poz. 592): odpisów dokonuje się "do końca tego
-- miesiąca, w którym [...] zbyto" — czyli miesiąc zbycia ma jeszcze
-- pełną ratę, a następny już żadnej.
--
-- `przyczyna_zbycia` trzyma kody ze słownika `TWykreslenie` schemy
-- `JPK_ST(1)` (pole G_19): S sprzedaż, X niedobór, K kradzież, D
-- darowizna, N wkład niepieniężny, I inne. Kody schemy, a nie własne
-- nazwy, z tego samego powodu co `sposob_nabycia` w migracji 0022: to
-- jest pytanie zadawane przy ZBYCIU, a nie przy generowaniu pliku rok
-- później — własny słownik trzeba by wtedy zgadywać na kody.
--
-- Od przyczyny zależy los wartości niezamortyzowanej. Przy ODPŁATNYM
-- ZBYCIU (S) jest ona kosztem uzyskania przychodu (art. 23 ust. 1 pkt 1
-- in fine: wydatki na nabycie "pomniejszone o sumę odpisów
-- amortyzacyjnych [...] są jednak kosztem [...] w przypadku odpłatnego
-- zbycia"). Przy pozostałych rządzą inne przepisy i inne warunki —
-- program przyjmuje je do ewidencji bez wpisu kosztowego i mówi o tym
-- wprost, zamiast wpisać kwotę na wyczucie.
--
-- `kpir_wpis_zbycia_id` wiąże zbycie z konkretnym wpisem księgi, tak jak
-- `odpis_amortyzacyjny.kpir_wpis_id` wiąże ratę. Bez tego wiązania nie
-- da się później odpowiedzieć, skąd w księdze wzięła się ta kwota.

ALTER TABLE srodek_trwaly ADD COLUMN data_zbycia TEXT;

ALTER TABLE srodek_trwaly ADD COLUMN przyczyna_zbycia TEXT
    CHECK (przyczyna_zbycia IN ('S', 'X', 'K', 'D', 'N', 'I'));

ALTER TABLE srodek_trwaly ADD COLUMN dokument_zbycia TEXT;

ALTER TABLE srodek_trwaly ADD COLUMN kpir_wpis_zbycia_id INTEGER
    REFERENCES kpir_wpis (id);
