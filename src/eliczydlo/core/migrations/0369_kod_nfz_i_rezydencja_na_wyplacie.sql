-- Kod oddziału NFZ to jeden z szesnastu kodów wojewódzkich: 01R (dolnośląski) do 16R (zachodniopomorski),
-- czyli dwie cyfry i litera R. Poprzednia kolumna przyjmowała tylko trzy cyfry, więc żaden prawdziwy kod
-- się w niej nie mieścił. Ta sama długość (3 znaki) mieści się w `t_KodNFZ_3` schematu ZUS (kedu_5_7).
--
-- SQLite nie zmienia CHECK kolumny, więc kolumna powstaje od nowa. Stare wartości trzycyfrowe nie są kodami
-- żadnego oddziału i się ich nie przenosi: kolumna zaczyna pusta, a człowiek wpisuje kod z listy
-- (`place osoba dane`). Zgłoszenie bez kodu odmawia z nazwą pola, zanim powstanie plik.
ALTER TABLE ubezpieczony ADD COLUMN kod_oddzialu_nfz_v2 TEXT
    CHECK (kod_oddzialu_nfz_v2 IS NULL OR kod_oddzialu_nfz_v2 IN (
        '01R', '02R', '03R', '04R', '05R', '06R', '07R', '08R',
        '09R', '10R', '11R', '12R', '13R', '14R', '15R', '16R'
    ));

ALTER TABLE ubezpieczony DROP COLUMN kod_oddzialu_nfz;

ALTER TABLE ubezpieczony RENAME COLUMN kod_oddzialu_nfz_v2 TO kod_oddzialu_nfz;
