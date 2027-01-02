"""Przykłady operacji modułu rdzen dla wspólnego testu wejść.

Przykład z wynikiem albo z odmową, której kod test sprawdza. Operacje kopii i aktualizacji
czytają config firmy, więc ich przykłady oznaczają `bez_firmy`, a wejścia dostają config, którego nie ma,
i dostają odmowę o braku configu. Kopia bazy oddaje plik, którego przykład sprawdza nazwę i typ.
"""

from __future__ import annotations

import tomllib
from datetime import date

from eliczydlo.moduly.rdzen.dane import Motyw, WynikMotywu, WynikSkrotow, ZalozonaFirma
from eliczydlo.moduly.rdzen.przepisy import BrakPrzepisu, WynikBrakow
from eliczydlo.moduly.rdzen.dane_historia import StronaHistorii
from eliczydlo.moduly.rdzen.dane_kopie import StanKopii
from eliczydlo.moduly.rdzen.dane_zapisy import ListaWpisow
from eliczydlo.przepisy.zbior import AKTY_PLIK
from eliczydlo.silnik import dziennik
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


def _zdarzenie_w_dzienniku(k: Kontekst) -> None:
    """Jeden wpis w dzienniku, żeby eksport miał treść. Dziennik bez wpisów daje pusty plik, a to poprawny wynik dla firmy bez zdarzeń."""
    dziennik.zapisz(k, "rdzen.firma_zmien", "firma", 1, None, {"nazwa": "Firma przykładowa"})


def _bez_configu(klucz: str, teksty: tuple[tuple[str, str], ...]) -> PrzykladOperacji:
    """Config firmy nie istnieje. Program sprawdza go przed polami, więc odmowa idzie na każdym wejściu tym samym kodem."""
    return PrzykladOperacji(
        klucz=klucz,
        opis="Config firmy nie istnieje, więc operacja odmawia przed wykonaniem.",
        przygotuj=_bez_stanu,
        teksty=teksty,
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    )


def _cel_do_kopii(k: Kontekst) -> None:
    """Dopisuje do configu aktywny cel wysyłki i katalogi z `[sciezki]`, żeby lista pokazała kopię jako możliwą do wysłania.

    Wysyłka bierze katalogi `biezace` i `eksport`, więc bez nich lista miałaby uwagę o brakującym kluczu.
    """
    for nazwa in ("biezace", "eksport"):
        (k.config.parent / nazwa).mkdir()
    tresc = k.config.read_text(encoding="utf-8")
    k.config.write_text(
        tresc.replace("[sciezki]\n", '[sciezki]\nbiezace = "biezace"\neksport = "eksport"\n', 1), encoding="utf-8"
    )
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
        opis="Firma z aktywnym celem wysyłki bez kopii: lista jest pusta, a uwaga mówi, co wysyłka obejmie.",
        przygotuj=_cel_do_kopii,
        teksty=(),
        wynik=StanKopii(
            wiersze=(),
            uwagi=("Wysyłka obejmie bazę i katalogi: biezace, eksport. Cel: przykladowy.",),
            ostatnie_odtworzenie=None,
            powod_blokady_wysylki="",
        ),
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
        opis="Firma z jednym wpisem w dzienniku: eksport oddaje dziennik jako plik jsonl o stałej nazwie.",
        przygotuj=_zdarzenie_w_dzienniku,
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
    _bez_configu("rdzen.firma_pokaz", (("dzien", "2026-01-01"),)),
    _bez_configu("rdzen.zmiana_sprawdz", (("zmiana", "NAZWISKO"), ("dzien_zmiany", "2026-01-01"))),
    _bez_configu(
        "rdzen.firma_zmien",
        (
            ("od", "2026-01-01"),
            ("nazwa", "Test"),
            ("regon", "Test"),
            ("krs", "Test"),
            ("email", "Test"),
            ("telefon", "Test"),
            ("pkd_glowny", "Test"),
            ("pkd_pozostale.0.kod", "Test"),
            ("adres_kraj", "Test"),
            ("adres_wojewodztwo", "Test"),
            ("adres_powiat", "Test"),
            ("adres_gmina", "Test"),
            ("adres_miejscowosc", "Test"),
            ("adres_ulica", "Test"),
            ("adres_nr_domu", "Test"),
            ("adres_nr_lokalu", "Test"),
            ("adres_kod_pocztowy", "Test"),
        ),
    ),
    _bez_configu("rdzen.urzad_zmien", (("od", "2026-01-01"), ("kod", "Test"))),
    _bez_configu("rdzen.forma_zmien", (("od", "2026-01-01"), ("forma", "SKALA"), ("ksiega", "KPIR"))),
    _bez_configu("rdzen.firma_zmiany", ()),
    _bez_configu("rdzen.firma_zmiane_wycofaj", (("zmiana_id", "1"), ("powod", "Test"))),
    _bez_configu(
        "rdzen.wplata_zapisz",
        (
            ("rodzaj", "PIT_ZALICZKA"),
            ("okres", "2026-01"),
            ("data", "2026-01-01"),
            ("kwota", "100.00"),
            ("zwrot", "tak"),
        ),
    ),
    _bez_configu(
        "rdzen.zlozenie_odnotuj",
        (("kanal", "URZAD"), ("rodzaj", "Test"), ("dzien", "2026-01-01"), ("status", "WYSLANE")),
    ),
    _bez_configu("rdzen.zlozenie_status", (("zlozenie_id", "1"), ("status", "WYSLANE"))),
    _bez_configu("rdzen.zlozenia", (("rok", "1"),)),
    _bez_configu("rdzen.zlozenie_cofnij", (("zlozenie_id", "1"), ("powod", "Test"))),
    _bez_configu("rdzen.zdarzenia", ()),
    _bez_configu("rdzen.zdarzenie_cofnij", (("zdarzenie_id", "1"), ("powod", "Test"))),
    _bez_configu("rdzen.wysylki", (("tylko_otwarte", "tak"),)),
    _bez_configu("rdzen.osoby", ()),
    _bez_configu("rdzen.osoba_wycofaj", (("osoba_id", "1"),)),
    _bez_configu("rdzen.osoba_przywroc", (("osoba_id", "1"),)),
    _bez_configu("rdzen.wspolnicy", (("dzien", "2026-01-01"),)),
    _bez_configu(
        "rdzen.wspolnik_zapisz",
        (
            ("od", "2026-01-01"),
            ("wspolnicy.0.osoba_id", "1"),
            ("wspolnicy.0.licznik", "1"),
            ("wspolnicy.0.mianownik", "1"),
            ("wspolnicy.0.forma", "SKALA"),
        ),
    ),
    _bez_configu("rdzen.regon_sprawdz", (("numer", "Test"), ("rodzaj", "PODMIOT"), ("dzien", "2026-01-01"))),
    _bez_configu(
        "rdzen.odpad_zapisz",
        (
            ("rok", "1"),
            ("kod", "Test"),
            ("niebezpieczny", "tak"),
            ("komunalny", "tak"),
            ("masa_kg", "100.00"),
        ),
    ),
    _bez_configu("rdzen.odpad_wycofaj", (("id", "1"), ("powod", "Test"))),
    _bez_configu("rdzen.bdo_sprawdz", (("rok", "1"), ("transport_cudzych", "tak"), ("pozwolenie", "tak"))),
    _bez_configu("rdzen.bdo_zlozone", (("rok", "1"), ("dzien_zlozenia", "2026-01-01"))),
    _bez_configu(
        "rdzen.bdo_zakonczenie",
        (("dzien", "2026-01-01"), ("ma_wpis", "tak"), ("sklada_sprawozdanie", "tak")),
    ),
    _bez_configu(
        "rdzen.srodowisko_oblicz",
        (("rok", "1"), ("oplaty.0.rodzaj", "GAZY_I_PYLY"), ("oplaty.0.kwota", "100.00")),
    ),
    _bez_configu(
        "rdzen.gotowka_sprawdz",
        (("dzien", "2026-01-01"), ("kierunek", "PRZYJETA"), ("kwota", "100.00"), ("za_towar", "tak")),
    ),
    _bez_configu("rdzen.pkd_sprawdz", (("dzien", "2026-01-01"),)),
    _bez_configu(
        "rdzen.pelnomocnictwo_oplata",
        (
            ("dzien", "2026-01-01"),
            ("rodzaj", "DEKLARACJE_ELEKTRONICZNE"),
            ("adresat", "URZAD_ALBO_SAD"),
            ("bliska_osoba", "tak"),
            ("ubezpieczenia", "tak"),
            ("stosunki", "1"),
        ),
    ),
    _bez_configu(
        "rdzen.srodowisko_zapisz",
        (("rok", "1"), ("oplaty.0.rodzaj", "GAZY_I_PYLY"), ("oplaty.0.kwota", "100.00")),
    ),
    _bez_configu("rdzen.srodowisko_zlozone", (("rok", "1"), ("dzien_zlozenia", "2026-01-01"))),
    _bez_configu("rdzen.haslo_zapisz", (("rodzaj", "P12_TEST"), ("haslo", "Test"))),
    _bez_configu("rdzen.kontrahenci", (("z_wycofanymi", "tak"),)),
    _bez_configu(
        "rdzen.kontrahent_dodaj",
        (
            ("nip", "Test"),
            ("kraj", "Test"),
            ("numer_zagraniczny", "Test"),
            ("nazwa", "Test"),
            ("adres", "Test"),
            ("powiazany", "tak"),
            ("bez_numeru", "tak"),
        ),
    ),
    _bez_configu(
        "rdzen.kontrahent_zmien",
        (("id", "1"), ("nazwa", "Test"), ("adres", "Test"), ("powiazany", "tak")),
    ),
    _bez_configu("rdzen.kontrahent_wycofaj", (("id", "1"),)),
    _bez_configu("rdzen.kontrahent_przywroc", (("id", "1"),)),
    _bez_configu("rdzen.kontrahent_pobierz", (("nip", "Test"),)),
    _bez_configu("rdzen.gus_zrodlo", (("srodowisko", "PRAWDZIWE"),)),
    _bez_configu(
        "rdzen.przeksztalcenie_plan",
        (("uchwala", "2026-01-01"), ("dzieli_majatek_w_likwidacji", "tak"), ("w_upadlosci", "tak")),
    ),
    _bez_configu(
        "rdzen.warunki_przeksztalcenia_jdg",
        (
            ("plan", "tak"),
            ("opinia_bieglego", "tak"),
            ("oswiadczenie", "tak"),
            ("organy", "tak"),
            ("akt_zalozycielski", "tak"),
            ("planowany_wpis", "2026-01-01"),
        ),
    ),
    _bez_configu(
        "rdzen.odpowiedzialnosc_po_przeksztalceniu",
        (("dzien_przeksztalcenia", "2026-01-01"), ("docelowa", "KAPITALOWA")),
    ),
    _bez_configu(
        "rdzen.polaczenie_plan",
        (
            ("tryb", "ZWYKLY"),
            ("zgromadzenie", "2026-01-01"),
            ("sprzeciw_wspolnika", "tak"),
            ("plan_na_stronie", "tak"),
        ),
    ),
    _bez_configu(
        "rdzen.podzial_spolki_plan",
        (("rodzaj", "PRZEJECIE"), ("uchwala", "2026-01-01"), ("plan_na_stronie", "tak")),
    ),
    _bez_configu(
        "rdzen.aport_dochod",
        (
            ("przedmiot", "SRODEK_TRWALY"),
            ("wartosc_rynkowa", "100.00"),
            ("podstawa_kosztu", "100.00"),
            ("odpisy", "100.00"),
            ("przejete_wartosci_z_ksiag", "tak"),
            ("spolka_opodatkowana_w_ue", "tak"),
            ("dzien", "2026-01-01"),
        ),
    ),
    _bez_configu(
        "rdzen.aport_wyrownanie",
        (("wartosc_wkladu", "100.00"), ("wartosc_zbywcza", "100.00"), ("dzien", "2026-01-01")),
    ),
    _bez_configu(
        "rdzen.zbycie_po_przeksztalceniu",
        (
            ("przychod", "100.00"),
            ("wartosc_podatkowa_majatku", "100.00"),
            ("wartosc_z_objecia", "100.00"),
            ("udzialy_zbywane", "1"),
            ("udzialy_razem", "1"),
            ("dzien", "2026-01-01"),
        ),
    ),
    _bez_configu(
        "rdzen.umowa_spolki_zapisz",
        (("dzien", "2026-01-01"), ("forma", "S24"), ("kapital", "100.00"), ("udzial", "100.00")),
    ),
    _bez_configu("rdzen.wpis_krs_zapisz", (("dzien", "2026-01-01"),)),
    _bez_configu("rdzen.zdarzenie_spolki_cofnij", (("zdarzenie_id", "1"), ("powod", "Test"))),
    _bez_configu("rdzen.zawiazanie", ()),
    _bez_configu(
        "rdzen.zawiazanie_zapisz",
        (("umowa_id", "1"), ("siedziba", "Test"), ("przedmiot", "Test"), ("czas_oznaczony", "tak")),
    ),
    _bez_configu("rdzen.zawiazanie_wycofaj", (("id", "1"), ("powod", "Test"))),
    _bez_configu(
        "rdzen.wycena_likwidacyjna",
        (
            ("dzien", "2026-01-01"),
            ("pozycje.0.nazwa", "Test"),
            ("pozycje.0.cena_sprzedazy_netto", "100.00"),
            ("pozycje.0.cena_nabycia", "100.00"),
            ("pozycje.0.umorzenie", "100.00"),
            ("pozycje.0.odpisy_utraty", "100.00"),
            ("rezerwa_na_koszty", "100.00"),
        ),
    ),
    _bez_configu(
        "rdzen.wspolnik_wystapil",
        (
            ("wspolnik_id", "Test"),
            ("ostatni_dzien", "2026-01-01"),
            ("dzien_otrzymania", "2026-01-01"),
            ("jedna_wyplata", "tak"),
            ("srodki", "100.00"),
            ("nadwyzka", "100.00"),
            ("wyplaty", "100.00"),
            ("wydatki_niekosztowe", "100.00"),
            ("wydatki_na_udzial", "100.00"),
            ("pozostali.0.osoba_id", "1"),
            ("pozostali.0.licznik", "1"),
            ("pozostali.0.mianownik", "1"),
            ("pozostali.0.forma", "SKALA"),
        ),
    ),
    _bez_configu("rdzen.wystapienie_cofnij", (("wspolnik_id", "Test"), ("powod", "Test"))),
    _bez_configu("rdzen.zawieszenia", ()),
    _bez_configu(
        "rdzen.zawies",
        (("od", "2026-01-01"), ("zatrudnienie", "BRAK"), ("opieka", "tak")),
    ),
    _bez_configu("rdzen.wznow", (("zawieszenie_id", "1"), ("dzien_wznowienia", "2026-01-01"))),
    _bez_configu("rdzen.zawieszenie_wycofaj", (("zawieszenie_id", "1"), ("powod", "Test"))),
    PrzykladOperacji(
        klucz="rdzen.osoba_zapisz",
        opis="Osoba współpracująca bez PESEL, z adresem podanym polami adres.<pole>: osoba dostaje numer 1.",
        przygotuj=_bez_stanu,
        teksty=(
            ("imie", "Anna"),
            ("nazwisko", "Testowa"),
            ("rola", "OSOBA_WSPOLPRACUJACA"),
            ("data_urodzenia", "1980-03-10"),
            ("kobieta", "tak"),
            ("adres.miejscowosc", "Przykładowo"),
            ("adres.ulica", "Ulica Testowa"),
            ("adres.nr_domu", "1"),
            ("adres.kod_pocztowy", "00-001"),
        ),
        wynik=1,
    ),
)
