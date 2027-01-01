-- Dziennik przeniesienia. Stara baza go nie ma, więc tabele nie wchodzą do los_tabel.tsv.
CREATE TABLE przeniesienie_ksiag (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  id_polecenia TEXT NOT NULL UNIQUE,
  rozpoczeto TEXT NOT NULL,
  zakonczono TEXT NOT NULL,
  wersja_programu TEXT NOT NULL,
  stara_migracja TEXT NOT NULL,
  kopia_sha256 TEXT NOT NULL,
  stare_skroty_json TEXT NOT NULL,
  nowe_skroty_json TEXT NOT NULL,
  granica_dziennika INTEGER NOT NULL,
  blokady_json TEXT NOT NULL,
  wybory_json TEXT NOT NULL,
  raport_json TEXT NOT NULL,
  utworzono TEXT NOT NULL
) STRICT;
CREATE TABLE przeniesienie_dziennik (
  dziennik_id INTEGER NOT NULL REFERENCES dziennik_zdarzen (id),
  stara_tabela TEXT NOT NULL,
  stare_id TEXT NOT NULL,
  PRIMARY KEY (dziennik_id, stara_tabela, stare_id)
) STRICT;
