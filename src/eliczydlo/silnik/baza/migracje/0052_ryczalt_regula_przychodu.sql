-- Reguła nabywcy: stały źródło i punkt przychodu ryczałtu dla jednego nabywcy. Kartoteka: reguła zmienia się w miejscu,
-- a cofnięcie to znacznik `wycofano`, bo ta sama reguła wraca po ponownym zapisie nabywcy.
CREATE TABLE regula_przychodu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nabywca_kraj TEXT NOT NULL CHECK (length(nabywca_kraj) = 2),
  nabywca_numer TEXT NOT NULL CHECK (trim(nabywca_numer) <> ''),
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('dzialalnosc','najem_prywatny')),
  punkt TEXT NOT NULL CHECK (punkt IN ('1','1b','2','2a','2b','3','4','5','6','7')),
  podmiot_powiazany INTEGER CHECK (podmiot_powiazany IN (0,1)),  -- NULL = brak odpowiedzi o powiązaniu
  wycofano TEXT,                                                 -- NULL = czynna
  utworzono TEXT NOT NULL,
  UNIQUE (nabywca_kraj, nabywca_numer)
) STRICT;
CREATE TRIGGER trg_regula_przychodu_usun BEFORE DELETE ON regula_przychodu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
