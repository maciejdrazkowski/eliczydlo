# `faktury`

Model faktury sprzedaży, numeracja ciągła, generator FA(3) XML, wizualizacja PDF.

## Numeracja

- Gdy `pierwsza_sprzedaz_wystawiona = false`, od rozpoczęcia działalności nie wystawiono żadnej
  faktury sprzedaży.
- Konsekwencja: **pierwsza faktura wystawiona przez program ma numer 1** w numeracji
  `FV/{rok}/{nn}` — nie trzeba nią obejmować żadnej wcześniejszej, ręcznie wystawionej faktury.
- Parametry `data_rozpoczecia` i `pierwsza_sprzedaz_wystawiona` są w `config.toml`
  (`[dzialalnosc]`), nie jako stałe w kodzie.

## Model sprzedaży: wyłącznie B2B/B2G

Klienci to wyłącznie firmy i instytucje publiczne (`config.toml`: `[dzialalnosc].model_sprzedazy
= "B2B_B2G"`). Konsekwencje dla tego modułu:

- **Brak kasy fiskalnej.** Moduł nie implementuje ewidencji sprzedaży bezrachunkowej.
- **Brak oznaczeń `RO`/`FP`** w rejestrze VAT / JPK_V7M — te ścieżki nie są budowane.

### Pierwsza sprzedaż do osoby prywatnej (B2C) = STOP i decyzja

Jeśli kiedykolwiek pojawi się klient będący osobą fizyczną nieprowadzącą działalności, **nie
wystawiać faktury tym modułem bez wcześniejszej decyzji użytkownika**. Sprzedaż B2C uruchamia:

1. obowiązek ewidencji na kasie fiskalnej (chyba że zwolnienie przedmiotowe/podmiotowe — do
   ustalenia w momencie zdarzenia, nie z góry),
2. zmiany w JPK_V7M (oznaczenia `RO`, ewentualnie `FP` przy fakturze do paragonu).

Ten moduł zakłada sprzedaż B2B/B2G.

## Zależności

`faktury` NIE zależy od `kpir` — wywołuje wyłącznie `core.stop_9a` (współdzielone z
`kpir`) i `ksef.wyslij`/`ksef.auth`. Zaksięgowanie przychodu w KPIR po udanym wystawieniu jest
sklejką na poziomie CLI (`eliczydlo.__main__._zaksieguj_przychod_z_faktury`), analogicznie do wzorca
`podatki`/`kpir` — **zbudowane**. `faktury wystaw` woła ją automatycznie po każdym wystawieniu, więc
faktura zawsze ląduje w KPIR w tej samej operacji: numer KSeF (jeśli już znany, tryb `online`) trafia
od razu do kolumny 3, a dla trybu `offline` wpis powstaje z pustą kolumną 3, uzupełnianą później przez
`ksef dosylka` przez `kpir.zamkniecie.uzupelnij_nr_ksef` (jedyny dozwolony wyjątek od blokady
zamkniętego miesiąca z — działa niezależnie od tego, czy miesiąc jest już zamknięty, dowód w
`tests/test_integracja_faktury_kpir.py`). Powiązanie wpisu KPIR z fakturą idzie przez
`kpir_wpis.zrodlo_typ='faktura_sprzedazy'` + `zrodlo_id=faktura_sprzedazy.id` (istniejące pole, nie
nowa kolumna).

- **`model.py`**: `DaneFaktury`/`Podmiot`/`PozycjaFaktury`. Status VAT sprzedawcy jest PARAMETREM
  (`tryb_vat: "vat" | "zwolniony_113"`), nie stałą — dziś (firma niezarejestrowana jako VAT czynny)
  używane jest `zwolniony_113`; po VAT-R przełącznik na `vat` nie wymaga zmiany kodu.
- **`numeracja.py`**: numeracja ciągła `FV/{rok}/{nn}`, odporna na przerwanie w połowie (transakcja
  `BEGIN IMMEDIATE`, żaden numer nie ginie ani się nie powtarza — dowód w
  `tests/test_faktury_numeracja.py`, w tym symulacja awarii między INSERT a COMMIT).
- **`fa3.py`**: generator XML FA(3) drzewem `lxml.etree` (bezpieczne escapowanie danych kontrahenta),
  zwalidowany wprost wobec `eliczydlo/core/schematy_xsd/schemat_FA(3)_v1-0E.xsd` dla obu trybów VAT.
- **`wystaw.py`**: orkiestracja — `core.stop_9a.sprawdz()` PRZED rezerwacją numeru (żeby blokada nie
  marnowała numeru), `kontrahenci.bialalista.sprawdz()` (wyłącznie ostrzeżenia), budowa+walidacja
  FA(3), zapis XML, wysyłka `ksef.wyslij` (tryb `online`) albo status `offline` (tryb `offline`, bez
  wysyłki — dosłanie to osobne polecenie `ksef dosylka`, patrz `ksef/README.md`). Od 1.01.2027 tryb
  `offline` wymaga flagi `--awaria` (stan awarii albo niedostępności KSeF, art. 106nf, 106ng, 106nh
  ustawy o VAT): okresowy wyjątek na faktury poza KSeF przy sprzedaży do 10 000 zł w miesiącu
  obowiązywał tylko do 31.12.2026 (art. 145m ustawy o VAT, Dz.U. 2025 poz. 1203), a odmowa biegnie
  PRZED rezerwacją numeru. Użycie flagi trafia do dziennika zdarzeń.
- **`wizualizacja.py`**: PDF z kodem QR KOD I
  (`segno`, format URL z `ksef/README.md`). **KOD II (offline) NIEZAIMPLEMENTOWANY** — wymaga
  certyfikatu offline KSeF (`core.sekrety`), którego pozyskanie jest osobną poza
  zakresem kodu; wizualizacja faktury offline pokazuje w tej wersji wyłącznie KOD I z etykietą
  `"OFFLINE"`. Szata graficzna należy do podmiotu: sekcja `[faktura]` w config.toml (`logo`,
  `znak_wodny`, `kolory`, `kontakt`; REGON w stopce z `[firma] regon`), czytana przez
  `marka_z_konfiguracji()` PRZED wysyłką do KSeF. Bez sekcji — ten sam układ bez logo, w czerni.
  Obrazy marki leżą obok configu (`marka/`), nie w gicie. Nazwy pozycji łamią się w wiersze
  (nigdy nie są obcinane), tabela przechodzi na kolejne strony, stopka numeruje „strona x z n”.

### Realny E2E na `api-test.ksef.mf.gov.pl`

`tests/test_faktury_wystaw_e2e_ksef_test.py` (`pytest -m ksef_test`) wystawia i wysyła fakturę jako
sprzedawca testowy (NIP 1122003017, self-signed certyfikat testowy) przez pełny łańcuch
`faktury.wystaw.wystaw()` — przykładowy wynik: numer KSeF
`1122003017-20260825-967E7C800000-E0`, status `przyjeta` (UPO odebrane w tej samej sesji).

### Blokady

- KOD II (certyfikat offline KSeF) — niezbudowane, czeka na pozyskanie certyfikatu offline. Jedyny
  pozostały brak w.
