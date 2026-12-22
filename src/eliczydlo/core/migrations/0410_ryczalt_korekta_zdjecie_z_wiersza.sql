-- Korekta punktu 4 dzieli kwotę między stawki (art. 12 ust. 1 pkt 4 ustawy o zryczałtowanym podatku), więc jedna
-- korekta schodzi z kilku wierszy. `korygowany_id` zostaje wpisem, który użytkownik skorygował: wszystkie wiersze
-- podziału wskazują go, a limit kwoty i komunikat liczą się od niego. Nowa kolumna `zdjeto_z_id` wskazuje wiersz,
-- z którego zeszła stawka, i to od niej liczy się, ile wiersza już zdjęto.
ALTER TABLE ryczalt_przychod ADD COLUMN zdjeto_z_id INTEGER REFERENCES ryczalt_przychod (id);

-- Dotychczasowa korekta wskazywała wiersz, z którego schodziła kwota, więc dla niej ta sama wartość idzie do nowej
-- kolumny. Wiersze podziału zapisane przed tą migracją mają wpis korygowany równy wierszowi źródłowemu: nie da się
-- z bazy odtworzyć, który wpis użytkownik korygował, więc ten związek zostaje bez zmian.
UPDATE ryczalt_przychod SET zdjeto_z_id = korygowany_id WHERE korygowany_id IS NOT NULL;
