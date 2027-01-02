-- Kontrole celno-skarbowe i korekta w ich trakcie. Kartoteka: wpis zmienia się przez dziennik, a cofnięcie to znacznik `wycofano`, nie usunięcie.
CREATE TABLE kontrola_celno_skarbowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  podatek TEXT NOT NULL CHECK (podatek IN ('VAT','PIT','CIT')),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  organ TEXT NOT NULL CHECK (length(trim(organ)) > 0),
  doreczono_upowaznienie TEXT NOT NULL CHECK (date(doreczono_upowaznienie) IS doreczono_upowaznienie),
  -- dzień doręczenia wyniku albo zawiadomienia o uwzględnieniu korekty; NULL, gdy kontrola trwa
  zakonczono TEXT CHECK (zakonczono IS NULL OR (date(zakonczono) IS zakonczono AND zakonczono >= doreczono_upowaznienie)),
  koniec TEXT CHECK (koniec IN ('wynik','zawiadomienie')),
  -- tylko przy wyniku kontroli
  nieprawidlowosci INTEGER CHECK (nieprawidlowosci IN (0,1)),
  uwzgledniono TEXT CHECK (uwzgledniono IS NULL OR (date(uwzgledniono) IS uwzgledniono AND uwzgledniono >= zakonczono)),
  przeksztalcono TEXT CHECK (przeksztalcono IS NULL OR (date(przeksztalcono) IS przeksztalcono AND przeksztalcono >= zakonczono)),
  wycofano TEXT,
  powod_wycofania TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((zakonczono IS NULL) = (koniec IS NULL)),
  CHECK (nieprawidlowosci IS NULL OR koniec = 'wynik'),
  CHECK ((uwzgledniono IS NULL AND przeksztalcono IS NULL) OR (koniec = 'wynik' AND nieprawidlowosci = 1)),
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;
CREATE TRIGGER trg_kontrola_celno_skarbowa_usun BEFORE DELETE ON kontrola_celno_skarbowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
