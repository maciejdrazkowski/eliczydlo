"""Przykłady operacji modułu ryczałt dla wspólnego testu wejść.

Każda z dziewięciu operacji ma przykład z wynikiem, a tam, gdzie odmowa jest możliwa, także przykład z odmową.
Operacje ewidencji i poprawek czytają firmę na ryczałcie, więc ich przykłady przenoszą firmę z JDG na skali
na ryczałt od 1 lipca 2026 r. Wiersze wstępne są takie jak w testach usług ryczałtu. Dane są fikcyjne.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_profile
from eliczydlo.moduly.rdzen.dane_profile import ZmienPodatek
from eliczydlo.moduly.rdzen.dane_zapisy import TabelaWpisu
from eliczydlo.moduly.ryczalt import usluga, usluga_zagranica
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu, WynikWpisu
from eliczydlo.moduly.ryczalt.dane_odliczenia import WynikOdliczenia
from eliczydlo.moduly.ryczalt.dane_sankcja import WynikDecyzji, WynikSankcji
from eliczydlo.moduly.ryczalt.dane_zagranica import MetodaZagraniczna, WynikZagranicy, ZapiszZagranice
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from tests.operacje.przyklad import PrzykladOperacji

NIP_NABYWCY = "1234563218"
NUMER_DOWODU = "FV/12/2026"
DATA_WPISU = date(2026, 12, 15)
OD_RYCZALTU = date(2026, 7, 1)
CECHY_SKALI = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
CECHY_RYCZALTU = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)


def _bez_stanu(k: Kontekst) -> None:
    """Operacja nie czyta stanu, który przykład musiałby przygotować, więc firma zostaje jak po założeniu."""


def _firma_ryczaltowa(k: Kontekst) -> Kontekst:
    """Zmienia podatek firmy od 1 lipca 2026 r. na ryczałt z ewidencją i zwraca kontekst z nową firmą.

    Sesja wczytuje firmę przed zmianą, a kolejne zapisy w przygotowaniu czytają cechy z kontekstu,
    więc dostają okresy już po zmianie.
    """
    usluga_profile.zmien_podatek(
        k,
        ZmienPodatek(od=OD_RYCZALTU, forma=Opodatkowanie.RYCZALT, ksiega=Ksiega.EWIDENCJA_RYCZALTU, zaliczki=None),
    )
    firma = Firma(
        id=k.firma.id,
        nazwa=k.firma.nazwa,
        okresy=(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 6, 30)), cechy=CECHY_SKALI),
            OkresCech(okno=Okno(od=OD_RYCZALTU, do=None), cechy=CECHY_RYCZALTU),
        ),
    )
    return replace(k, firma=firma)


def _ryczalt(k: Kontekst) -> None:
    _firma_ryczaltowa(k)


def _dowod_fv(*, bez_nabywcy: bool | None = None) -> DodajPrzychod:
    return DodajPrzychod(
        data_uzyskania=DATA_WPISU,
        numer_dowodu=NUMER_DOWODU,
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        bez_kontrahenta=bez_nabywcy,
        nr_ksef=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        data_otrzymania=None,
        uwagi=None,
        pozycje=(PozycjaPrzychodu(punkt=Punkt.P5, kwota=Decimal("5000"), vat_nalezny=None, powiazany=None),),
    )


def _wpis_fv(k: Kontekst) -> None:
    usluga.dodaj_przychod(_firma_ryczaltowa(k), _dowod_fv())


def _wpis_fv_bez_nabywcy(k: Kontekst) -> None:
    # Wpis z zaznaczonym brakiem nabywcy blokuje późniejsze uzupełnienie nabywcy.
    usluga.dodaj_przychod(_firma_ryczaltowa(k), _dowod_fv(bez_nabywcy=True))


def _zapis_zagranicy() -> ZapiszZagranice:
    return ZapiszZagranice(
        rok=2026,
        wspolnik_id=None,
        kraj="DE",
        metoda=MetodaZagraniczna.ODLICZENIE,
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        przychod=Decimal("30000"),
        punkt4=Decimal("0"),
        podatek_zaplacony=Decimal("2000"),
        raj=False,
        punkt4_powiazany=None,
    )


def _zagranica_de(k: Kontekst) -> None:
    usluga_zagranica.zapisz_zagranice(_firma_ryczaltowa(k), _zapis_zagranicy())


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ryczalt.odliczenie_zapisz",
        opis="Zwrot świadczeń 200 zł za 2026 r.: kwota odliczenia zostaje zapisana.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("tytul", "ZWROT_SWIADCZEN"), ("kwota", "200")),
        wynik=WynikOdliczenia(
            id=1,
            tabela=TabelaWpisu.KWOTA_WPISANA,
            zdanie="Zapisano odliczenie za 2026 rok: 200,00 zł.",
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.odliczenie_zapisz",
        opis="Odliczenie 0 zł za 2026 r.: odmowa, kwota musi być większa od zera.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("tytul", "ZWROT_SWIADCZEN"), ("kwota", "0")),
        wynik=None,
        kod_odmowy="ryczalt.odliczenie_niedodatnie",
    ),
    PrzykladOperacji(
        klucz="ryczalt.przychod_dodaj",
        opis="Dowód z 15 grudnia 2026 r., punkt 5, 5 000 zł w firmie na ryczałcie: wpis zostaje w ewidencji.",
        przygotuj=_ryczalt,
        teksty=(
            ("data_uzyskania", "2026-12-15"),
            ("numer_dowodu", NUMER_DOWODU),
            ("zrodlo", "DZIALALNOSC"),
            ("pozycje.0.punkt", "P5"),
            ("pozycje.0.kwota", "5000"),
        ),
        wynik=WynikWpisu(
            wpisy=(1,),
            numer_dowodu=NUMER_DOWODU,
            data_uzyskania=DATA_WPISU,
            miesiac=Okres.miesiac(2026, 12),
            kwota_razem=Decimal("5000"),
            uwagi=(),
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.przychod_dodaj",
        opis="Dowód z datą 5 stycznia 2027 r., a dziś jest 31 grudnia 2026 r.: odmowa, data jest z przyszłości.",
        przygotuj=_ryczalt,
        teksty=(
            ("data_uzyskania", "2027-01-05"),
            ("numer_dowodu", NUMER_DOWODU),
            ("zrodlo", "DZIALALNOSC"),
            ("pozycje.0.punkt", "P5"),
            ("pozycje.0.kwota", "5000"),
        ),
        wynik=None,
        kod_odmowy="ryczalt.data_z_przyszlosci",
    ),
    PrzykladOperacji(
        klucz="ryczalt.zagranica_zapisz",
        opis="Kraj DE za 2026 r., metoda odliczenia, przychód 30 000 zł: kraj zostaje zapisany.",
        przygotuj=_ryczalt,
        teksty=(
            ("rok", "2026"),
            ("kraj", "DE"),
            ("metoda", "ODLICZENIE"),
            ("zrodlo", "DZIALALNOSC"),
            ("przychod", "30000"),
            ("punkt4", "0"),
            ("podatek_zaplacony", "2000"),
            ("raj", "nie"),
        ),
        wynik=WynikZagranicy(
            rok=2026,
            wspolnik_id=None,
            kod="DE.ODLICZENIE.D",
            zdanie="Zapisano kraj DE za 2026 rok.",
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.zagranica_zapisz",
        opis="Kraj DE za 2026 r. jest już zapisany dla działalności: odmowa, wpis trzeba najpierw cofnąć.",
        przygotuj=_zagranica_de,
        teksty=(
            ("rok", "2026"),
            ("kraj", "DE"),
            ("metoda", "ODLICZENIE"),
            ("zrodlo", "DZIALALNOSC"),
            ("przychod", "30000"),
            ("punkt4", "0"),
            ("podatek_zaplacony", "2000"),
            ("raj", "nie"),
        ),
        wynik=None,
        kod_odmowy="ryczalt.zagranica_zapisana",
    ),
    PrzykladOperacji(
        klucz="ryczalt.zagranica_cofnij",
        opis="Zapisany kraj DE za 2026 r. zostaje cofnięty: wpis znika z listy, a zapis zostaje w dzienniku.",
        przygotuj=_zagranica_de,
        teksty=(("rok", "2026"), ("kod", "DE.ODLICZENIE.D"), ("powod", "Pomyłka w kraju.")),
        wynik=WynikZagranicy(
            rok=2026,
            wspolnik_id=None,
            kod="DE.ODLICZENIE.D",
            zdanie="Cofnięto wpis DE.ODLICZENIE.D za 2026 rok.",
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.zagranica_cofnij",
        opis="Kraj CH za 2026 r. nie jest zapisany: odmowa, nie ma czego cofnąć.",
        przygotuj=_ryczalt,
        teksty=(("rok", "2026"), ("kod", "CH.ODLICZENIE.D"), ("powod", "Nic nie ma.")),
        wynik=None,
        kod_odmowy="ryczalt.zagranica_brak_wpisu",
    ),
    PrzykladOperacji(
        klucz="ryczalt.przychod_popraw",
        opis="Dowód 5 000 zł poprawiony na 4 600 zł: storno i poprawka dają zmianę o minus 400 zł.",
        przygotuj=_wpis_fv,
        teksty=(("wpis_id", "1"), ("powod", "Błąd rachunkowy w kwocie."), ("kwota", "4600")),
        wynik=WynikWpisu(
            wpisy=(2, 3),
            numer_dowodu=NUMER_DOWODU,
            data_uzyskania=DATA_WPISU,
            miesiac=Okres.miesiac(2026, 12),
            kwota_razem=Decimal("-400.00"),
            uwagi=(),
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.przychod_popraw",
        opis="Wpis o numerze, którego nie ma w ewidencji: odmowa, nic nie zostaje poprawione.",
        przygotuj=_ryczalt,
        teksty=(("wpis_id", "999"), ("powod", "Pomyłka."), ("kwota", "4600")),
        wynik=None,
        kod_odmowy="ryczalt.brak_wpisu",
    ),
    PrzykladOperacji(
        klucz="ryczalt.przychod_zmniejsz",
        opis="Rabat 400 zł z dowodu na 5 000 zł: zmniejszenie zostaje zapisane i obniża przychód o 400 zł.",
        przygotuj=_wpis_fv,
        teksty=(
            ("numer_dokumentu", "RAB/12/2026"),
            ("dzien_dokumentu", "2026-12-20"),
            ("pozycje.0.wpis_id", "1"),
            ("pozycje.0.kwota", "400"),
        ),
        wynik=WynikWpisu(
            wpisy=(2,),
            numer_dowodu="RAB/12/2026",
            data_uzyskania=date(2026, 12, 20),
            miesiac=Okres.miesiac(2026, 12),
            kwota_razem=Decimal("-400.00"),
            uwagi=(),
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.przychod_zmniejsz",
        opis="Zmniejszenie 5 001 zł przy wpisie 5 000 zł: odmowa, zmniejszenie jest większe niż wpis.",
        przygotuj=_wpis_fv,
        teksty=(
            ("numer_dokumentu", "RAB/12/2026"),
            ("dzien_dokumentu", "2026-12-20"),
            ("pozycje.0.wpis_id", "1"),
            ("pozycje.0.kwota", "5001"),
        ),
        wynik=None,
        kod_odmowy="ryczalt.zmniejszenie_za_duze",
    ),
    PrzykladOperacji(
        klucz="ryczalt.nabywca_uzupelnij",
        opis="Wpis bez danych nabywcy dostaje kraj PL i numer: kwota wpisu zostaje bez zmian.",
        przygotuj=_wpis_fv,
        teksty=(("wpis_id", "1"), ("kontrahent_kraj", "PL"), ("kontrahent_numer", NIP_NABYWCY)),
        wynik=WynikWpisu(
            wpisy=(1,),
            numer_dowodu=NUMER_DOWODU,
            data_uzyskania=DATA_WPISU,
            miesiac=Okres.miesiac(2026, 12),
            kwota_razem=Decimal("0.00"),
            uwagi=(),
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.nabywca_uzupelnij",
        opis="Wpis z zaznaczonym brakiem nabywcy: odmowa, dane nabywcy są już ustalone.",
        przygotuj=_wpis_fv_bez_nabywcy,
        teksty=(("wpis_id", "1"), ("kontrahent_kraj", "PL"), ("kontrahent_numer", NIP_NABYWCY)),
        wynik=None,
        kod_odmowy="ryczalt.nabywca_juz_ustalony",
    ),
    PrzykladOperacji(
        klucz="ryczalt.sankcja_pokaz",
        opis="Przychód 10 000 zł z punktu 5 spoza ewidencji: ryczałt 4 250 zł, bo 5 razy 8,5 % to 42,5 %.",
        przygotuj=_ryczalt,
        teksty=(
            ("dzien", "2026-08-31"),
            ("przychod", "10000"),
            ("punkt", "P5"),
            ("sprzedaz_rolna", "nie"),
        ),
        wynik=WynikSankcji(podstawa=Decimal("10000"), ryczalt=Decimal("4250")),
    ),
    PrzykladOperacji(
        klucz="ryczalt.sankcja_pokaz",
        opis="Przychód 10 000 zł z punktu 1: ryczałt 7 500 zł, bo 5 razy 17 % przekracza granicę 75 %.",
        przygotuj=_ryczalt,
        teksty=(
            ("dzien", "2026-08-31"),
            ("przychod", "10000"),
            ("punkt", "P1"),
            ("sprzedaz_rolna", "nie"),
        ),
        wynik=WynikSankcji(podstawa=Decimal("10000"), ryczalt=Decimal("7500")),
    ),
    PrzykladOperacji(
        klucz="ryczalt.sankcja_pokaz",
        opis="Przychód równy zero: odmowa, sankcja nie ma podstawy.",
        przygotuj=_ryczalt,
        teksty=(
            ("dzien", "2026-08-31"),
            ("przychod", "0"),
            ("punkt", "P5"),
            ("sprzedaz_rolna", "nie"),
        ),
        wynik=None,
        kod_odmowy="ryczalt.sankcja_kwota",
    ),
    PrzykladOperacji(
        klucz="ryczalt.sankcja_pokaz",
        opis="Firma na skali z KPiR: odmowa, sankcja dotyczy tylko firmy na ryczałcie.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-08-31"),
            ("przychod", "10000"),
            ("punkt", "P5"),
            ("sprzedaz_rolna", "nie"),
        ),
        wynik=None,
        kod_odmowy="ryczalt.inna_forma",
    ),
    PrzykladOperacji(
        klucz="ryczalt.decyzja_organu_zapisz",
        opis="Decyzja organu za 2026 r.: przychód 900 zł i ryczałt 383 zł zostają zapisane jako dwa wpisy.",
        przygotuj=_ryczalt,
        teksty=(("rok", "2026"), ("przychod", "900"), ("ryczalt", "383")),
        wynik=WynikDecyzji(
            zdanie="Zapisano decyzję organu za 2026 rok: przychód 900,00 zł, ryczałt 383,00 zł.",
        ),
    ),
    PrzykladOperacji(
        klucz="ryczalt.decyzja_organu_zapisz",
        opis="Firma na skali przez cały 2026 r.: decyzja o ryczałcie za ten rok odmawia, bo nie była na ryczałcie.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("przychod", "900"), ("ryczalt", "383")),
        wynik=None,
        kod_odmowy="ryczalt.inna_forma",
    ),
    PrzykladOperacji(
        klucz="ryczalt.decyzja_organu_zapisz",
        opis="Decyzja z przychodem równym zero: odmowa, kwota musi być większa od zera.",
        przygotuj=_ryczalt,
        teksty=(("rok", "2026"), ("przychod", "0"), ("ryczalt", "0")),
        wynik=None,
        kod_odmowy="ryczalt.sankcja_kwota",
    ),
    PrzykladOperacji(
        klucz="ryczalt.prawo_sprawdz",
        opis="Działalność zaczyna się w 2027 r. bez daty pierwszego przychodu: odmowa, bez niej nie ma terminu startu.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rok", "2027"),
            ("rozpoczyna", "tak"),
            ("karta_teraz", "nie"),
            ("karta_rok_wczesniej", "nie"),
            ("pierwszy_przychod", ""),
        ),
        wynik=None,
        kod_odmowy="ryczalt.brak_pierwszego_przychodu",
    ),
    PrzykladOperacji(
        klucz="ryczalt.utrata_sprawdz",
        opis="Praca ze stosunku pracy 15 grudnia 2026 r. bez odpowiedzi o czynności: odmowa, pole jest wymagane.",
        przygotuj=_ryczalt,
        teksty=(
            ("przyczyna", "PRACODAWCA"),
            ("dzien", "2026-12-15"),
            ("byla_rok_wczesniej", "nie"),
            ("tylko_energia_oze", "nie"),
            ("malzonek_na_skali", "nie"),
            ("czynnosci_ze_stosunku_pracy", ""),
        ),
        wynik=None,
        kod_odmowy="ryczalt.brak_odpowiedzi",
    ),
    PrzykladOperacji(
        klucz="ryczalt.oswiadczenie_termin",
        opis="Oświadczenie ze wskazanym wspólnikiem, którego firma nie ma: odmowa, wspólnik nie istnieje.",
        przygotuj=_bez_stanu,
        teksty=(
            ("wspolnik_id", "nieznany"),
            ("rodzaj", "RYCZALT"),
            ("pierwszy_przychod", "2026-12-15"),
            ("zlozono", ""),
            ("rozpoczyna", "nie"),
        ),
        wynik=None,
        kod_odmowy="firma.brak_wspolnika",
    ),
    PrzykladOperacji(
        klucz="ryczalt.zbycie_sprawdz",
        opis="Składnik niskocenny bez wartości początkowej 15 grudnia 2026 r.: odmowa, bez wartości nie ma progu.",
        przygotuj=_ryczalt,
        teksty=(
            ("dzien", "2026-12-15"),
            ("rodzaj", "RUCHOMY"),
            ("grupa", "NISKOCENNY"),
            ("przychod", "1000"),
            ("wartosc_poczatkowa", ""),
            ("wycofano", ""),
            ("nabyto", ""),
        ),
        wynik=None,
        kod_odmowy="ryczalt.brak_wartosci_poczatkowej",
    ),
    PrzykladOperacji(
        klucz="ryczalt.stawka_zastepcza_sprawdz",
        opis="Same punkt 5 bez ewidencji każdego rodzaju: odmowa, jedna stawka dla całego przychodu.",
        przygotuj=_ryczalt,
        teksty=(
            ("dzien", "2026-12-15"),
            ("punkty.0.punkt", "P5"),
            ("ewidencja_dla_kazdego_rodzaju", "tak"),
        ),
        wynik=None,
        kod_odmowy="ryczalt.jedna_stawka",
    ),
    PrzykladOperacji(
        klucz="ryczalt.wolny_zawod_sprawdz",
        opis="Zawód spoza listy, fryzjer, 15 grudnia 2026 r.: odmowa, zawodu nie ma w tabeli.",
        przygotuj=_ryczalt,
        teksty=(
            ("dzien", "2026-12-15"),
            ("zawod", "fryzjer"),
            ("zatrudnia_do_istoty_zawodu", "nie"),
        ),
        wynik=None,
        kod_odmowy="ryczalt.zawod_spoza_listy",
    ),
    PrzykladOperacji(
        klucz="ryczalt.zwolnienie_sprawdz",
        opis="Punkt 152 z art. 21 ust. 1 PIT, 15 grudnia 2026 r.: odmowa, te punkty mają własny limit.",
        przygotuj=_ryczalt,
        teksty=(("dzien", "2026-12-15"), ("kod", "152"), ("przychod", "1000")),
        wynik=None,
        kod_odmowy="ryczalt.zwolnienie_do_limitu",
    ),
    PrzykladOperacji(
        klucz="ryczalt.rzetelnosc_sprawdz",
        opis="Błędne wpisy -1 za rok 2026: odmowa, kwota nie może być ujemna.",
        przygotuj=_ryczalt,
        teksty=(("dzien", "2026-12-31"), ("bledne_wpisy", "-1")),
        wynik=None,
        kod_odmowy="ryczalt.kwota_ujemna",
    ),
)
