"""Przykłady operacji modułu rdzen dla wspólnego testu wejść.

Przykład z wynikiem albo z odmową, której kod test sprawdza. Operacje kopii i aktualizacji
czytają config firmy, więc ich przykłady oznaczają `bez_firmy`, a wejścia dostają config, którego nie ma,
i dostają odmowę o braku configu. Kopia bazy oddaje plik, którego przykład sprawdza nazwę i typ.
"""

from __future__ import annotations

import tomllib
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane import Motyw, WynikMotywu, WynikSkrotow, ZalozonaFirma
from eliczydlo.moduly.rdzen.przepisy import BrakPrzepisu, WynikBrakow
from eliczydlo.moduly.rdzen.dane_historia import StronaHistorii
from eliczydlo.moduly.rdzen.dane_kapital import ZapisanyKapital
from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import ListaWspolnikow
from eliczydlo.moduly.rdzen.dane_kopie import StanKopii
from eliczydlo.moduly.rdzen.dane_zapisy import ListaWpisow
from eliczydlo.przepisy.zbior import AKTY_PLIK
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik
from eliczydlo.moduly.rdzen.dane_kurs import ListaKursow
from eliczydlo.moduly.rdzen.dane_wersja import WynikWersji
from eliczydlo.moduly.rdzen.usluga_wersja import odmowa_nieznana, wersja_programu
from eliczydlo.silnik.porty import Wydanie
from tests.atrapy.porty import AtrapaWydan, atrapy_portow
from tests.operacje.przyklad import PrzykladOperacji

NIP = "1234563218"
ADRES_WYDANIA = "https://github.com/maciejdrazkowski/eliczydlo/releases/tag/v9.0.0"

# Fikcyjny zbiór: jeden fakt obowiązuje od 2027 r., więc za 2026 r. brakuje wartości. Dzień stanu prawnego
# bierze się z akty.toml, bo tak czyta go każdy zbiór.
FAKT_PRZEPISOW = """
[[fakt]]
klucz = "rdzen.minimalne_wynagrodzenie"
nazwa = "Minimalne wynagrodzenie za pracę"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "rok_kalendarzowy"
gdzie_szukac = "rozporządzenie testowe"

[[fakt.wersja]]
od = 2027-01-01
do = 2027-12-31
koniec = "nastepna_wartosc"
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "§ 2" }
wartosc = "5000"
podstawy = [{ eli = "DU/1991/350", jednostka = "§ 2" }]
"""

with AKTY_PLIK.open("rb") as _plik_akty:
    STAN_PRAWNY: date = tomllib.load(_plik_akty)["stan_prawny"]


def _bez_stanu(k: Kontekst) -> None:
    """Zakładanie firmy tworzy ją samo, więc przykład nie przygotowuje stanu."""


def _cel_do_kopii(k: Kontekst) -> None:
    """Dopisuje do configu aktywny cel wysyłki, żeby lista pokazała kopię jako możliwą do wysłania."""
    with k.config.open("a", encoding="utf-8") as plik:
        plik.write(
            '\n[[backup.cele]]\nnazwa = "przykladowy"\nsciezka = "zdalny:"\n'
            "szyfrowanie_wymagane = true\naktywny = true\n"
        )


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="rdzen.firma_zaloz",
        opis="JDG na skali, VAT zwolniony, dzień rozpoczęcia 1 stycznia 2027.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nip", NIP),
            ("nazwa", "Firma przykładowa"),
            ("forma", "JDG"),
            ("opodatkowanie", "SKALA"),
            ("vat", "ZWOLNIONY"),
            ("data_rozpoczecia", "2027-01-01"),
            ("katalog", "firma-przykladowa"),
        ),
        wynik=ZalozonaFirma(nip=NIP, config="firma-przykladowa/config.toml"),
    ),
    PrzykladOperacji(
        klucz="rdzen.firma_zaloz",
        opis="Karta podatkowa jest odrzucana przy polu opodatkowanie.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nip", NIP),
            ("nazwa", "Firma przykładowa"),
            ("forma", "JDG"),
            ("opodatkowanie", "KARTA"),
            ("vat", "ZWOLNIONY"),
            ("data_rozpoczecia", "2027-01-01"),
            ("katalog", "firma-przykladowa"),
        ),
        wynik=None,
        kod_odmowy="rdzen.karta_podatkowa",
    ),
    PrzykladOperacji(
        klucz="rdzen.baza_aktualizuj",
        opis="Config firmy nie istnieje, więc aktualizacja odmawia przed kopią.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia_zrob",
        opis="Config firmy nie istnieje, więc kopia odmawia przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(("raz_dziennie", "tak"),),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia_wyslij",
        opis="Config firmy nie istnieje, więc wysyłka odmawia przed kopią i przed portem.",
        przygotuj=_bez_stanu,
        teksty=(("raz_dziennie", "tak"),),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia_wyslij_potwierdz",
        opis="Config firmy nie istnieje, więc wysyłka z potwierdzeniem odmawia przed kopią i przed portem.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.pliki_wyslij",
        opis="Config firmy nie istnieje, więc wysyłka plików odmawia przed portem.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.pliki_stan",
        opis="Config firmy nie istnieje, więc lista brakujących plików odmawia przed odczytem.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.pliki_ponow",
        opis="Config firmy nie istnieje, więc ponowienie zapisu odmawia przed dyskiem.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopie",
        opis="Firma z aktywnym celem wysyłki bez kopii: lista jest pusta, a blokady wysyłki nie ma.",
        przygotuj=_cel_do_kopii,
        teksty=(),
        wynik=StanKopii(wiersze=(), uwagi=(), ostatnie_odtworzenie=None, powod_blokady_wysylki=""),
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia_sprawdz",
        opis="Config firmy nie istnieje, więc próbne odtworzenie kopii odmawia przed odczytem.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia_sprawdz_plik",
        opis="Plik kopii nie istnieje, więc sprawdzenie odmawia bez otwierania firmy.",
        przygotuj=_bez_stanu,
        teksty=(("sciezka", "/nieistnieje/kopia.sqlite"),),
        wynik=None,
        kod_odmowy="rdzen.kopia_nieczytelna",
    ),
    PrzykladOperacji(
        klucz="rdzen.baza_sprawdz",
        opis="Config firmy nie istnieje, więc sprawdzenie bazy odmawia przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopie",
        opis="Config firmy nie istnieje, więc lista odmawia przed odczytem katalogu kopii.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.wpisy",
        opis="Firma bez wpisów: lista oświadczeń na 2027-01 jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(("tabela", "OSWIADCZENIE"), ("okres", "2027-01")),
        wynik=ListaWpisow(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="rdzen.wpis_cofnij",
        opis="Nie ma czynnego oświadczenia o numerze 999, więc cofnięcie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("tabela", "OSWIADCZENIE"), ("wpis_id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="rdzen.wpisu_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.kursy",
        opis="Firma bez kursów NBP: lista za 2027-01 jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(("okres", "2027-01"),),
        wynik=ListaKursow(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="rdzen.kurs_cofnij",
        opis="Nie ma czynnego kursu o numerze 999, więc cofnięcie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("kurs_id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="rdzen.kurs_nieznany",
    ),
    PrzykladOperacji(
        klucz="rdzen.kurs_wpisz",
        opis="Kurs za 7 jednostek nie istnieje w tabeli A, więc wpis odmawia przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(
            ("waluta", "JPY"),
            ("dzien", "2027-01-08"),
            ("jednostek", "7"),
            ("kurs", "2,5765"),
            ("tabela", "250/A/NBP/2027"),
            ("data", "2027-01-06"),
        ),
        wynik=None,
        kod_odmowy="rdzen.kurs_jednostki",
    ),
    PrzykladOperacji(
        klucz="rdzen.kurs_pobierz",
        opis="Tabela NBP nie istnieje za żaden z 20 dni wstecz, więc pobranie odmawia bez zapisu.",
        przygotuj=_bez_stanu,
        teksty=(("waluta", "EUR"), ("dzien", "2025-01-06")),
        wynik=None,
        kod_odmowy="rdzen.brak_kursu",
        porty=atrapy_portow,
    ),
    PrzykladOperacji(
        klucz="rdzen.skroty_ustaw",
        opis="Skróty wyłączone: zapis do okno.toml i wynik mówi, że są wyłączone.",
        przygotuj=_bez_stanu,
        teksty=(("wlaczone", "nie"),),
        wynik=WynikSkrotow(wlaczone=False),
    ),
    PrzykladOperacji(
        klucz="rdzen.motyw_ustaw",
        opis="Motyw jasny: zapis do okno.toml i wynik mówi, że motyw jest jasny.",
        przygotuj=_bez_stanu,
        teksty=(("motyw", "JASNY"),),
        wynik=WynikMotywu(motyw=Motyw.JASNY),
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia",
        opis="Firma z bazą: kopia oddaje plik sqlite o nazwie firmy, do odczytu.",
        przygotuj=_bez_stanu,
        teksty=(),
        # Nazwa niesie NIP firmy, tak jak oczekuje strona przy pobraniu kopii z serwera
        wynik=Plik(nazwa=f"eliczydlo-kopia-{NIP}.sqlite", typ_mime="application/vnd.sqlite3", tresc=b""),
    ),
    PrzykladOperacji(
        klucz="rdzen.historia_eksport",
        opis="Firma z bazą: eksport oddaje dziennik jako plik jsonl o stałej nazwie.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=Plik(nazwa="dziennik.jsonl", typ_mime="application/x-ndjson", tresc=b""),
    ),
    PrzykladOperacji(
        klucz="rdzen.historia",
        opis="Firma bez zdarzeń: lista historii jest pusta, a uwaga mówi, że dziennik nie ma jeszcze wpisów.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=StronaHistorii(
            wiersze=(),
            uwagi=("Nie ma jeszcze zdarzeń.",),
            strona=1,
            stron=1,
            razem=0,
            wszystkich=0,
            udanych=0,
            nieudanych=0,
            do_sprawdzenia=0,
        ),
    ),
    PrzykladOperacji(
        klucz="rdzen.przepisy_braki",
        opis="Fakt obowiązuje od 2027 r., więc za 2026 r. brakuje wartości i odmowa wskazuje, gdzie szukać.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"),),
        wynik=WynikBrakow(
            rok=2026,
            braki=(
                BrakPrzepisu(
                    klucz="rdzen.minimalne_wynagrodzenie",
                    nazwa="Minimalne wynagrodzenie za pracę",
                    od=date(2026, 1, 1),
                    dotyczy="",
                    gdzie_szukac="rozporządzenie testowe",
                ),
            ),
            stan_prawny=STAN_PRAWNY,
        ),
        przepisy=(("rdzen.toml", FAKT_PRZEPISOW),),
    ),
    PrzykladOperacji(
        klucz="rdzen.o_programie",
        opis="Config firmy nie istnieje, więc ekran O programie odmawia przed odczytem.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.przepis_pokaz",
        opis="Bez klucza i bez pary ELI z jednostką przepis nie jest wskazany, więc pokaz odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-12-31"),),
        wynik=None,
        kod_odmowy="rdzen.przepis_wejscie",
    ),
    PrzykladOperacji(
        klucz="rdzen.wersja_sprawdz",
        opis="Repozytorium podaje wydanie 9.0.0, więc program jest starszy i pokazuje, co dalej.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=WynikWersji(
            lokalna=wersja_programu(),
            najnowsza="v9.0.0",
            jest_nowa=True,
            adres=ADRES_WYDANIA,
            co_dalej="Zamknij program i uruchom nowy instalator. Kopia ksiąg powstanie przed ich aktualizacją.",
        ),
        porty=lambda: atrapy_portow(wydania=AtrapaWydan(wydanie=Wydanie(numer="v9.0.0", adres=ADRES_WYDANIA))),
    ),
    PrzykladOperacji(
        klucz="rdzen.wersja_sprawdz",
        opis="Sieć nie odpowiada, więc sprawdzenie odmawia i nic nie pokazuje jako wyniku.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="rdzen.wersja_nieznana",
        porty=lambda: atrapy_portow(wydania=AtrapaWydan(blad=odmowa_nieznana())),
    ),
    PrzykladOperacji(
        klucz="rdzen.wersja_sprawdz",
        opis="Repozytorium podaje numer, którego program nie rozumie, więc sprawdzenie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="rdzen.wersja_nieczytelna",
        porty=lambda: atrapy_portow(wydania=AtrapaWydan(wydanie=Wydanie(numer="najnowsze", adres=ADRES_WYDANIA))),
    ),
    PrzykladOperacji(
        klucz="rdzen.niewyplacalnosc_sprawdz",
        opis="Same dzień badania bez żadnej danej: sprawdzenie odmawia i niczego nie zapisuje.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2027-01-02"),),
        wynik=None,
        kod_odmowy="rdzen.brak_danych_niewyplacalnosci",
    ),
    PrzykladOperacji(
        klucz="rdzen.niewyplacalnosc_zapisz",
        opis="Firma JDG z terminem 1.10.2026 i badaniem 31.12.2026: podstawy jeszcze nie ma, więc zapis odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-12-31"), ("najstarszy_termin", "2026-10-01")),
        wynik=None,
        kod_odmowy="rdzen.brak_podstawy_upadlosci",
    ),
    PrzykladOperacji(
        klucz="rdzen.odpowiedzialnosc_sprawdz",
        opis="Firma JDG: odpowiedzialność członków zarządu dotyczy tylko spółki z o.o., więc sprawdzenie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-12-31"),
            ("rodzaj", "CYWILNY"),
            ("kwota", "50000"),
            ("egzekucja_bezskuteczna", "tak"),
            ("w_kadencji", "tak"),
            ("wniosek_albo_restrukturyzacja_w_czasie", "nie"),
            ("bez_winy", "nie"),
            ("bez_szkody", "nie"),
            ("wskazano_mienie", "nie"),
            ("egzekucja_przez_zarzad", "nie"),
            ("byly_czlonek", "nie"),
            ("postepowanie_po_odejsciu", "nie"),
            ("dlug_nie_istnieje", "nie"),
        ),
        wynik=None,
        kod_odmowy="rdzen.tylko_spolka_zoo",
    ),
    PrzykladOperacji(
        klucz="rdzen.decyzja_termin",
        opis="Firma JDG: termin decyzji o odpowiedzialności osoby trzeciej dotyczy tylko spółki z o.o., więc odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("termin_platnosci", "2026-12-30"),),
        wynik=None,
        kod_odmowy="rdzen.tylko_spolka_zoo",
    ),
    PrzykladOperacji(
        klucz="rdzen.niewyplacalnosc_zamknij",
        opis="Nie ma ostrzeżenia o numerze 999, więc zamknięcie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("obliczenie_id", "999"), ("sposob", "WNIOSEK_ZLOZONY"), ("dzien", "2027-01-20")),
        wynik=None,
        kod_odmowy="rdzen.brak_ostrzezenia",
    ),
    PrzykladOperacji(
        klucz="rdzen.kapital_poczatkowy_zapisz",
        opis="Kapitał 5000 zł od 1.01.2025: wpis dostaje numer 1.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2025-01-01"), ("kapital", "5000")),
        wynik=ZapisanyKapital(id=1, dzien=date(2025, 1, 1), kapital=Decimal("5000")),
    ),
    PrzykladOperacji(
        klucz="rdzen.kapital_poczatkowy_zapisz",
        opis="Kapitał 0 zł: zapis odmawia, bo kapitał musi być większy od zera.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2025-01-01"), ("kapital", "0")),
        wynik=None,
        kod_odmowy="rdzen.kapital_zero",
    ),
    PrzykladOperacji(
        klucz="rdzen.kapital_poczatkowy_wycofaj",
        opis="Nie ma wpisu kapitału o numerze 999, więc cofnięcie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "pomyłka")),
        wynik=None,
        kod_odmowy="rdzen.kapital_poczatkowy_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.wyplata_sprawdz",
        opis="Nie ma zapisanego kapitału zakładowego, więc sprawdzenie wypłaty odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("tytul", "DYWIDENDA"), ("dzien", "2026-06-30"), ("kwota", "1000"), ("aktywa_netto", "25000")),
        wynik=None,
        kod_odmowy="rdzen.brak_kapitalu",
    ),
    PrzykladOperacji(
        klucz="rdzen.udzialowiec_dodaj",
        opis="Anna Testowa bez osoby z kartoteki: wspólnik dostaje numer 1.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nazwa", "Anna Testowa"),
            ("osoba_fizyczna", "tak"),
            ("adres", "ul. Testowa 1"),
        ),
        wynik=1,
    ),
    PrzykladOperacji(
        klucz="rdzen.udzialowiec_powiaz",
        opis="Nie ma wspólnika o numerze 999, więc połączenie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("udzialowiec_id", "999"), ("osoba_id", "1")),
        wynik=None,
        kod_odmowy="rdzen.udzialowiec_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.udzialowiec_wycofaj",
        opis="Nie ma wspólnika o numerze 999, więc wycofanie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "pomyłka")),
        wynik=None,
        kod_odmowy="rdzen.udzialowiec_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.udzialy_obejmij",
        opis="Nie ma wspólnika o numerze 1, więc objęcie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-06-30"),
            ("jeden_udzial_na_wspolnika", "nie"),
            ("pozycje.0.udzialowiec_id", "1"),
            ("pozycje.0.liczba", "100"),
            ("pozycje.0.wartosc_nominalna", "50"),
            ("pozycje.0.cena_objecia", "50"),
            ("pozycje.0.glosow_na_udzial", "1"),
            ("pozycje.0.mnoznik_dywidendy", "1"),
            ("pozycje.0.uprzywilejowanie_likwidacja", "nie"),
        ),
        wynik=None,
        kod_odmowy="rdzen.udzialowiec_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.udzialy_zbyj",
        opis="Nie ma zbywcy o numerze 1, więc zbycie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zbywca_id", "1"),
            ("nabywca_id", "2"),
            ("forma", "PODPISY_POSWIADCZONE"),
            ("dzien_umowy", "2027-03-10"),
            ("dzien_zawiadomienia", "2027-03-15"),
            ("dowod", "tak"),
            ("liczba", "10"),
            ("wartosc_nominalna", "50"),
            ("glosow_na_udzial", "1"),
            ("mnoznik_dywidendy", "1"),
            ("uprzywilejowanie_likwidacja", "nie"),
        ),
        wynik=None,
        kod_odmowy="rdzen.udzialowiec_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.udzialy_cofnij",
        opis="Nie ma ruchu o numerze 999, więc cofnięcie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("ruch_id", "999"), ("powod", "pomyłka")),
        wynik=None,
        kod_odmowy="rdzen.ruch_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.lista_wspolnikow",
        opis="Bez kapitału zakładowego lista wspólników pokazuje brak kapitału.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-06-30"),),
        wynik=ListaWspolnikow(
            wiersze=(),
            uwagi=("Nie ma zapisanego kapitału zakładowego.",),
            kapital=None,
            obciazenia=(),
        ),
    ),
    PrzykladOperacji(
        klucz="rdzen.obciazenie_zapisz",
        opis="Nie ma wspólnika o numerze 999, więc zastaw odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("udzialowiec_id", "999"),
            ("rodzaj", "ZASTAW"),
            ("na_rzecz", "Bank Testowy"),
            ("liczba", "10"),
            ("prawo_glosu", "nie"),
            ("od", "2027-03-01"),
        ),
        wynik=None,
        kod_odmowy="rdzen.udzialowiec_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.obciazenie_zakoncz",
        opis="Nie ma czynnego obciążenia o numerze 999, więc zakończenie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("ostatni_dzien", "2027-03-31")),
        wynik=None,
        kod_odmowy="rdzen.obciazenie_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.zwolanie_sprawdz",
        opis="E-mail bez zgody na zawiadomienia elektroniczne, bo zgoda ma formę BRAK, więc zwołanie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2027-01-20"),
            ("umowa_wymaga_pisemnej", "nie"),
            ("zawiadomienia.0.udzialowiec_id", "1"),
            ("zawiadomienia.0.sposob", "EMAIL"),
            ("zawiadomienia.0.wyslano", "2027-01-05"),
            ("zawiadomienia.0.forma_zgody", "BRAK"),
            ("zawiadomienia.0.dzien_zgody", "2026-11-20"),
        ),
        wynik=None,
        kod_odmowy="rdzen.zawiadomienie_bez_zgody",
    ),
    PrzykladOperacji(
        klucz="rdzen.pelnomocnik_sprawdz",
        opis="Pełnomocnictwo dokumentowe z 2.12.2026 ma jeszcze starą formę, więc odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-12-02"),
            ("forma", "DOKUMENTOWA"),
            ("umowa_wymaga_pisemnej", "nie"),
            ("czlonek_zarzadu_lub_pracownik", "nie"),
        ),
        wynik=None,
        kod_odmowy="rdzen.pelnomocnictwo_zla_forma",
    ),
    PrzykladOperacji(
        klucz="rdzen.dokumenty_termin",
        opis="Żądanie sprzed początku reguły nie ma terminu, więc odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2023-12-04"),),
        wynik=None,
        kod_odmowy="przepisy.brak_reguly",
    ),
    PrzykladOperacji(
        klucz="rdzen.porzadek_sprawdz",
        opis="Wynik roku z częścią grosza nie przechodzi sprawdzenia pełnych groszy.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2027-06-30"),
            ("punkty.0.rodzaj", "ZATWIERDZENIE_SPRAWOZDANIA"),
            ("wynik_roku", "1.001"),
            ("podzial_poza_zgromadzeniem", "nie"),
        ),
        wynik=None,
        kod_odmowy="rdzen.kwota_bledna",
    ),
    PrzykladOperacji(
        klucz="rdzen.strata_sprawdz",
        opis="Strata roku z częścią grosza nie przechodzi sprawdzenia pełnych groszy.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2025-12-31"),
            ("strata_roku", "1.001"),
            ("straty_ubiegle", "0"),
            ("kapital_zapasowy", "0"),
            ("kapitaly_rezerwowe", "0"),
        ),
        wynik=None,
        kod_odmowy="rdzen.kwota_bledna",
    ),
    PrzykladOperacji(
        klucz="rdzen.umowa_zarzadu_sprawdz",
        opis="Firma JDG: umowa z członkiem zarządu dotyczy tylko spółki z o.o., więc sprawdzenie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-06-30"),
            ("osoba_id", "1"),
            ("reprezentant", "ZARZAD"),
            ("forma", "USTNA"),
        ),
        wynik=None,
        kod_odmowy="rdzen.tylko_spolka_zoo",
    ),
    PrzykladOperacji(
        klucz="rdzen.oswiadczenie_wspolnika_sprawdz",
        opis="Firma JDG: oświadczenie jedynego wspólnika dotyczy tylko spółki z o.o., więc sprawdzenie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-06-30"), ("forma", "USTNA")),
        wynik=None,
        kod_odmowy="rdzen.tylko_spolka_zoo",
    ),
    PrzykladOperacji(
        klucz="rdzen.konkurencja_sprawdz",
        opis="Firma JDG: zakaz konkurencji członka zarządu dotyczy tylko spółki z o.o., więc sprawdzenie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-06-30"),
            ("spolka_osobowa_lub_organ", "nie"),
            ("udzial", "0.10"),
            ("powoluje_zarzad", "nie"),
            ("zgoda", "nie"),
        ),
        wynik=None,
        kod_odmowy="rdzen.tylko_spolka_zoo",
    ),
)
