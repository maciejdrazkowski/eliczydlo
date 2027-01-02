-- Kontrole, postępowania i unikanie opodatkowania. Kartoteka: wpis zmienia się przez dziennik, a cofnięcie to znacznik `wycofano`, nie usunięcie.
CREATE TABLE postepowanie_podatkowe (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('kontrola','postepowanie','unikanie')),
  organ TEXT NOT NULL CHECK (length(trim(organ)) > 0),
  podatek TEXT NOT NULL CHECK (podatek IN ('VAT','PIT','CIT')),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  wszczeto TEXT NOT NULL CHECK (date(wszczeto) IS wszczeto),
  zakonczono TEXT CHECK (zakonczono IS NULL OR (date(zakonczono) IS zakonczono AND zakonczono >= wszczeto)),
  -- NULL w toku i przy kontroli; przy zakończonym postępowaniu 1, gdy decyzja określiła zobowiązanie
  decyzja INTEGER CHECK (decyzja IN (0,1)),
  -- zawiadomienie o unikaniu opodatkowania, dla innych rodzajów zawsze NULL
  doreczono_zawiadomienie TEXT CHECK (doreczono_zawiadomienie IS NULL OR
    (date(doreczono_zawiadomienie) IS doreczono_zawiadomienie AND doreczono_zawiadomienie >= wszczeto)),
  wycofano TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((decyzja IS NOT NULL) = (rodzaj <> 'kontrola' AND zakonczono IS NOT NULL)),
  CHECK (doreczono_zawiadomienie IS NULL OR rodzaj = 'unikanie')) STRICT;
CREATE TRIGGER trg_postepowanie_podatkowe_usun BEFORE DELETE ON postepowanie_podatkowe
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
