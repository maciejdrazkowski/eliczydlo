"""Wzornik składników i ekranów wzorcowych na danych fikcyjnych.

Wzornik nie ma trasy w programie użytkownika. `zapisz` rysuje strony do katalogu, żeby człowiek
obejrzał je przy scaleniu, a straż wyglądu sprawdza ich HTML. Wszystkie nazwy i kwoty są wymyślone.
"""

from __future__ import annotations

import re
import shutil
import sys
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from markupsafe import Markup

from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.strona.aplikacja import KATALOG_STATYCZNY
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Brak,
    CzescDanych,
    Czynnosc,
    Filtr,
    Formularz,
    Grupa,
    GrupaMenu,
    Kolumna,
    Komorka,
    Komunikat,
    Odbiorca,
    Para,
    PasekDzialan,
    Pole,
    PozycjaMenu,
    PozycjaWyboru,
    PrzepisWidoku,
    Podsumowanie,
    Potwierdzenie,
    Pusto,
    Rama,
    RodzajCzynnosci,
    RodzajKolumny,
    RodzajPola,
    Sekcja,
    SladWidoku,
    StanWysylki,
    Szerokosc,
    Szkic,
    Szukanie,
    Tabela,
    TabelaPol,
    Ton,
    UstalenieWidoku,
    WariantWidoku,
    Warianty,
    Wiersz,
    WierszPol,
    WymaganaZgoda,
    WynikWysylki,
    Zestawienie,
    Zgoda,
    ZgodyTabeli,
)

_STAWKI = (("23", "23 %"), ("8", "8 %"), ("5", "5 %"), ("0", "0 %"))

RAMA_FIRMY = Rama(
    firma="Firma Testowa",
    adres_firm="/firma",
    nip="1234563218",
    okres="Listopad 2026",
    adres_okresow="/miesiac?okres=2026-11",
    poprzedni="/miesiac?okres=2026-10",
    nastepny="/miesiac?okres=2026-12",
    znajdz="/znajdz",
    stan_danych="Stan z 11:20",
    dzialy=(
        PozycjaMenu("Dziś", "/", ikona="dzis"),
        PozycjaMenu("Sprzedaż", "/sprzedaz", ikona="sprzedaz"),
        PozycjaMenu("Zakupy", "/zakupy", czeka="2", ikona="zakupy"),
        PozycjaMenu("Rozliczenie", "/rozliczenie", ikona="rozliczenie"),
        PozycjaMenu("Doradca", "/doradca", ikona="doradca"),
    ),
    w_dziale=(
        GrupaMenu(
            "Rozliczenie",
            (
                PozycjaMenu("Miesiąc", "/miesiac", aktywna=True),
                PozycjaMenu("Bank", "/bank", czeka="6"),
            ),
        ),
    ),
    wiecej=(
        GrupaMenu(
            "Firma",
            (PozycjaMenu("Firmy", "/firmy"), PozycjaMenu("Ustawienia", "/ustawienia")),
        ),
    ),
)

RAMA_TYLKO_ODCZYT = replace(RAMA_FIRMY, tylko_odczyt="Tylko do odczytu. Okres jest zamknięty.")
RAMA_DLUGA_NAZWA = replace(
    RAMA_FIRMY,
    firma="Przedsiębiorstwo Handlowo-Usługowe Przykładowa Spółka z ograniczoną odpowiedzialnością",
)


@dataclass(frozen=True, slots=True)
class Wzorzec:
    # Jedno makro w jednym stanie; `argumenty` idą w kolejności parametrów makra
    makro: str
    argumenty: tuple[object, ...]
    rama: Rama = RAMA_FIRMY
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class Wybrany:
    # Panel wybranego wiersza: to, co pokazuje ekran listy po kliknięciu
    tytul: str
    dane: tuple[Para, ...]
    pytanie: Warianty | None = None
    koszt: SladWidoku | None = None
    formularze: tuple[Formularz, ...] = ()
    czynnosci: tuple[Czynnosc, ...] = ()


@dataclass(frozen=True, slots=True)
class EkranZakupy:
    zdanie: str
    dodaj: Czynnosc
    lista: Tabela
    adres_listy: str
    dzialania: PasekDzialan
    wybrany: Wybrany | None = None
    rama: Rama = RAMA_FIRMY
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class EkranSprzedaz:
    zdanie: str
    dodaj: Czynnosc
    lista: Tabela
    adres_listy: str
    wybrany: Wybrany | None = None
    rama: Rama = RAMA_FIRMY
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class EkranNowaFaktura:
    zdanie: str
    faktura: Formularz
    razem: Podsumowanie
    dzialania: PasekDzialan
    rama: Rama = RAMA_FIRMY
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class EkranMiesiac:
    zdanie: str
    kwota: SladWidoku
    zdanie_kwoty: str
    zobowiazania: Tabela
    pozycje: Tabela
    adres_listy: str
    dzialania: PasekDzialan
    wybrany: Wybrany | None = None
    rama: Rama = RAMA_FIRMY
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class EkranSprawdz:
    potwierdzenie: Potwierdzenie
    rama: Rama = RAMA_FIRMY
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class EkranWynik:
    tytul: str
    wynik: WynikWysylki
    rama: Rama = RAMA_FIRMY
    komunikat: Komunikat | None = None


Strona = (
    Wzorzec
    | EkranZakupy
    | EkranSprzedaz
    | EkranNowaFaktura
    | EkranMiesiac
    | EkranSprawdz
    | EkranWynik
)


def _zapis(etykieta: str, id_polecenia: str, formularz: str) -> Czynnosc:
    return Czynnosc(
        etykieta,
        f"/op/{id_polecenia}",
        RodzajCzynnosci.ZAPIS,
        id_polecenia=id_polecenia,
        formularz=formularz,
    )


def _wiersz_pozycji(nr: int, nazwa: str, cena: str) -> WierszPol:
    k = f"pozycje.{nr}"
    return WierszPol(
        pola=(
            Pole(f"{k}.nazwa", "Nazwa", RodzajPola.TEKST, nazwa, szerokosc=Szerokosc.L),
            Pole(f"{k}.ilosc", "Ilość", RodzajPola.LICZBA, "1", szerokosc=Szerokosc.XS),
            Pole(f"{k}.jednostka", "Jedn.", RodzajPola.TEKST, "szt.", szerokosc=Szerokosc.XS),
            Pole(f"{k}.cena", "Cena netto", RodzajPola.KWOTA, cena, szerokosc=Szerokosc.S),
            Pole(
                f"{k}.stawka",
                "Stawka",
                RodzajPola.LISTA,
                "23",
                wybory=_STAWKI,
                wybrane="23",
                szerokosc=Szerokosc.XS,
            ),
        ),
    )


_POZYCJE_FAKTURY = TabelaPol(
    "pozycje",
    "Pozycje",
    (_wiersz_pozycji(0, "Projekt strony", "1 000,00"), _wiersz_pozycji(1, "Opieka", "250,00")),
    "Dodaj pozycję",
)

_NABYWCA = Sekcja(
    "Nabywca",
    (
        Pole(
            "nabywca",
            "Nabywca",
            RodzajPola.PODPOWIEDZ,
            "Kancelaria",
            podpowiedz="Nazwa podpowiada z kartoteki.",
            klucz_wyboru="nabywca.wybor",
            wybory=(("1", "Kancelaria Testowa sp.k., ul. Przykładowa 1"),),
            wybrane="1",
        ),
    ),
)


def _formularz_faktury(przycisk: bool) -> Formularz:
    return Formularz(
        id="faktura",
        zapis=_zapis("Sprawdź fakturę", "wystaw-1", "faktura"),
        czesci=(
            _NABYWCA,
            _POZYCJE_FAKTURY,
            Sekcja(
                "Daty i zapłata",
                (
                    Pole("data_wystawienia", "Data wystawienia", RodzajPola.DATA, "16.11.2026"),
                    Pole(
                        "data_sprzedazy",
                        "Data sprzedaży",
                        RodzajPola.DATA,
                        blad="Podaj datę sprzedaży.",
                    ),
                ),
            ),
            Sekcja(
                "Rzadsze przypadki",
                (Pole("uwagi", "Uwagi", RodzajPola.DLUGI_TEKST, opcjonalne=True),),
                zwinieta=True,
            ),
        ),
        przelicz="/op/faktury/wystaw/formularz",
        przycisk=przycisk,
    )


_TABELA_POL_BLAD = TabelaPol(
    "pozycje",
    "Pozycje",
    _POZYCJE_FAKTURY.wiersze,
    "Dodaj pozycję",
    blad="Dodaj co najmniej jedną pozycję.",
)

_WARIANTY = Warianty(
    id="zakup-a114",
    pytanie="Czy to wydatek firmowy?",
    warianty=(
        WariantWidoku("tak", "Tak, w całości", (Para("VAT", "2 507,00 zł"),), wybrany=True),
        WariantWidoku("nie", "Nie, prywatny", (Para("VAT", "2 737,00 zł"),)),
        WariantWidoku(
            "pozniej",
            "Zostaw na później",
            (),
            odmowa="Odłożyć można tylko do końca miesiąca.",
        ),
    ),
    zapis=_zapis("Przygotuj nową wersję", "wariant-1", "zakup-a114"),
    stan_prawny=date(2026, 12, 15),
)

_SLAD_ZOBOWIAZAN = SladWidoku(
    klucz="do-zaplaty",
    nazwa="Do zapłaty",
    wartosc="6 783,16 zł",
    skladniki=(
        SladWidoku(klucz="zus", nazwa="ZUS społeczne", wartosc="1 926,76 zł"),
        SladWidoku(klucz="zdrowotna", nazwa="ZUS zdrowotna", wartosc="512,40 zł"),
    ),
    ustalenia=(
        UstalenieWidoku("VAT", "2 737,00 zł", "Podatek w deklaracji jest w pełnych złotych."),
    ),
)

_ZOBOWIAZANIA = Tabela(
    id="zobowiazania",
    podpis="Zobowiązania",
    kolumny=(
        Kolumna("termin", "Termin", RodzajKolumny.DATA),
        Kolumna("co", "Co"),
        Kolumna("kwota", "Kwota", RodzajKolumny.KWOTA),
    ),
    wiersze=(
        Wiersz("zus", "", (Komorka("21.12.2026"), Komorka("ZUS społeczne"), Komorka("1 926,76 zł"))),
        Wiersz("vat", "", (Komorka("28.12.2026"), Komorka("VAT"), Komorka("2 737,00 zł"))),
    ),
    pusto=Pusto("Nie ma zobowiązań w tym miesiącu."),
)

_POZYCJE_MIESIACA = Tabela(
    id="pozycje",
    podpis="Pozycje miesiąca",
    kolumny=(
        Kolumna("data", "Data", RodzajKolumny.DATA),
        Kolumna("kontrahent", "Kontrahent"),
        Kolumna("brutto", "Brutto", RodzajKolumny.KWOTA),
        Kolumna("stan", "Stan", RodzajKolumny.STAN),
    ),
    wiersze=(
        Wiersz(
            "papier",
            "/miesiac/papier",
            (
                Komorka("18.11.2026"),
                Komorka("Papier Test"),
                Komorka("304,83"),
                Komorka("sprawdź", ton=Ton.UWAGA),
            ),
            grupa="sprawdz",
            zgoda=Zgoda.ZAZNACZONA,
            kod="papier-1",
        ),
        Wiersz(
            "sklep",
            "/miesiac/sklep",
            (
                Komorka("14.11.2026"),
                Komorka("Sklep Testowy"),
                Komorka("1 230,00"),
                Komorka("odpowiedz", ton=Ton.UWAGA),
            ),
            grupa="odpowiedz",
        ),
        Wiersz(
            "fundacja",
            "/miesiac/fundacja",
            (
                Komorka("16.11.2026"),
                Komorka("Fundacja Testowa"),
                Komorka("4 674,00"),
                Komorka("gotowe"),
            ),
            grupa="gotowe",
        ),
    ),
    pusto=Pusto("W listopadzie nie ma dokumentów.", Czynnosc("Dodaj dokument", "/dokumenty/nowy")),
    grupy=(
        Grupa("odpowiedz", "Odpowiedz", 1, opis="brakuje decyzji"),
        Grupa("sprawdz", "Sprawdź", 1, opis="propozycja bez Twojej reguły"),
        Grupa("gotowe", "Gotowe", 1),
    ),
    zgody=ZgodyTabeli(
        id="przyjecie",
        przyjmij=_zapis("Przyjmij", "przyjmij-1", "przyjecie"),
        przelicz="/doradca/zgody",
    ),
)

# Panel ekranu nie pokazuje wariantów: ich główny przycisk stałby obok przyjęcia w pasku.
# Wariant pokazuje osobny stan makra `warianty`.
_WYBRANY_MIESIAC = Wybrany(
    tytul="Zakup od Sklep Testowy",
    dane=(Para("Data", "14.11.2026"), Para("Netto", "1 000,00 zł")),
    czynnosci=(Czynnosc("Pokaż dokument", "/dokumenty/sklep"),),
)

_TABELA_FAKTUR = Tabela(
    id="faktury",
    podpis="Faktury sprzedaży",
    kolumny=(
        Kolumna("numer", "Numer"),
        Kolumna("data", "Data", RodzajKolumny.DATA, drugorzedna=True),
        Kolumna("nabywca", "Nabywca"),
        Kolumna("brutto", "Brutto, zł", RodzajKolumny.KWOTA),
        Kolumna("zaplata", "Zapłata", RodzajKolumny.STAN),
        Kolumna("ksef", "KSeF", RodzajKolumny.STAN, drugorzedna=True),
    ),
    wiersze=(
        Wiersz(
            "16",
            "/faktury/16",
            (
                Komorka("FV/2026/16"),
                Komorka("16.11.2026"),
                Komorka("Fundacja Testowa"),
                Komorka("4 674,00"),
                Komorka("do 30.11.2026"),
                Komorka("przyjęta"),
            ),
        ),
        Wiersz(
            "15",
            "/faktury/15",
            (
                Komorka("FV/2026/15"),
                Komorka("10.11.2026"),
                Komorka("Kancelaria Testowa sp.k."),
                Komorka("5 535,00"),
                Komorka("12 dni po", ton=Ton.UWAGA),
                Komorka("przyjęta"),
            ),
            wybrany=True,
        ),
    ),
    pusto=Pusto("Nie ma jeszcze faktur w listopadzie.", Czynnosc("Nowa faktura", "/faktury/nowa")),
    filtry=(
        Filtr("Wszystkie", 2, "/faktury"),
        Filtr("Niezapłacone", 1, "/faktury?filtr=niezaplacone", aktywny=True),
        Filtr("Do wysłania", 0, "/faktury?filtr=do-wyslania"),
    ),
    szukanie=Szukanie(adres="/faktury", etykieta="Szukaj numeru albo nabywcy"),
    suma=(
        Komorka("Razem"),
        Komorka(""),
        Komorka(""),
        Komorka("10 209,00"),
        Komorka(""),
        Komorka(""),
    ),
    nastepne="/faktury?od=2",
)

_TABELA_GRUP = Tabela(
    id="zakupy",
    podpis="Zakupy",
    kolumny=(
        Kolumna("sprzedawca", "Sprzedawca"),
        Kolumna("data", "Data", RodzajKolumny.DATA),
        Kolumna("brutto", "Brutto", RodzajKolumny.KWOTA),
        Kolumna("stan", "Stan", RodzajKolumny.STAN),
    ),
    wiersze=(
        Wiersz(
            "a114",
            "/zakupy/a114",
            (
                Komorka("Sklep Testowy"),
                Komorka("14.11.2026"),
                Komorka("1 230,00 zł"),
                Komorka("odpowiedz", ton=Ton.UWAGA),
            ),
            grupa="czeka",
            wybrany=True,
        ),
        Wiersz(
            "r88",
            "/zakupy/r88",
            (
                Komorka("Test GmbH"),
                Komorka("12.11.2026"),
                Komorka("500,00 €"),
                Komorka("czeka na kurs", ton=Ton.UWAGA),
            ),
            grupa="czeka",
        ),
    ),
    pusto=Pusto("Nie ma jeszcze zakupów."),
    grupy=(Grupa("czeka", "Czeka na Ciebie", 2),),
)

_TABELA_PUSTA = Tabela(
    id="pusta",
    podpis="Brak wyników",
    kolumny=(Kolumna("numer", "Numer"), Kolumna("brutto", "Brutto", RodzajKolumny.KWOTA)),
    wiersze=(),
    pusto=Pusto("Żadna faktura nie pasuje do »test«.", Czynnosc("Wyczyść szukanie", "/faktury")),
)

_TABELA_ZGOD = Tabela(
    id="faktury-zgody",
    podpis="Faktury do przyjęcia",
    kolumny=(Kolumna("numer", "Numer"), Kolumna("kwota", "Kwota", RodzajKolumny.KWOTA)),
    wiersze=(
        Wiersz("1", "", (Komorka("FV/2026/16"), Komorka("4 674,00")), zgoda=Zgoda.ZAZNACZONA, kod="a"),
        Wiersz("2", "", (Komorka("FV/2026/15"), Komorka("5 535,00")), zgoda=Zgoda.PUSTA, kod="b"),
    ),
    pusto=Pusto("Nie ma faktur do przyjęcia."),
    zgody=ZgodyTabeli(
        id="przyjecie-faktur",
        przyjmij=_zapis("Przyjmij zaznaczone", "przyjmij-faktury", "przyjecie-faktur"),
        przelicz="/faktury/zgody",
    ),
)

_ZESTAWIENIE = Zestawienie(
    id="rejestr",
    podpis="Rejestr sprzedaży",
    kolumny=(
        Kolumna("lp", "Lp", RodzajKolumny.LICZBA),
        Kolumna("numer", "Numer"),
        Kolumna("data", "Data", RodzajKolumny.DATA),
        Kolumna("netto", "Netto", RodzajKolumny.KWOTA),
        Kolumna("vat", "VAT", RodzajKolumny.KWOTA),
        Kolumna("brutto", "Brutto", RodzajKolumny.KWOTA),
        Kolumna("uwagi", "Uwagi", drugorzedna=True),
    ),
    wiersze=(
        Wiersz(
            "1",
            "",
            (
                Komorka("1"),
                Komorka("FV/2026/15"),
                Komorka("10.11.2026"),
                Komorka("4 500,00"),
                Komorka("1 035,00"),
                Komorka("5 535,00"),
                Komorka("Wysłana"),
            ),
        ),
    ),
    pusto=Pusto("Rejestr jest pusty."),
    suma=(
        Komorka(""),
        Komorka("Razem"),
        Komorka(""),
        Komorka("4 500,00"),
        Komorka("1 035,00"),
        Komorka("5 535,00"),
        Komorka(""),
    ),
)

_POTWIERDZENIE_TABELA = Tabela(
    id="potwierdzenie-pozycje",
    podpis="Pozycje",
    kolumny=(Kolumna("nazwa", "Nazwa"), Kolumna("kwota", "Kwota", RodzajKolumny.KWOTA)),
    wiersze=(
        Wiersz("1", "", (Komorka("Projekt strony"), Komorka("1 000,00 zł"))),
        Wiersz("2", "", (Komorka("Opieka"), Komorka("500,00 zł"))),
    ),
    pusto=Pusto("Brak pozycji."),
)


def _potwierdzenie(wykonaj: Czynnosc, przepisz: str = "") -> Potwierdzenie:
    return Potwierdzenie(
        pytanie="Wysłać tę fakturę do KSeF?",
        czesci=(
            CzescDanych(
                "Nabywca",
                dane=(Para("Nabywca", "Kancelaria Testowa sp.k., ul. Przykładowa 1"),),
                zmien=Czynnosc("Zmień", "/op/faktury/wystaw"),
            ),
            CzescDanych("Pozycje", tabela=_POTWIERDZENIE_TABELA, zmien=Czynnosc("Zmień", "/op/faktury/wystaw")),
        ),
        skutki=(
            "Faktura dostanie kolejny numer.",
            "Trafi do KSeF, środowisko produkcyjne. Potem zmienisz ją tylko korektą.",
            "Zapisze się w księgach za listopad.",
        ),
        wykonaj=wykonaj,
        wroc=Czynnosc("Wróć", "/op/faktury/wystaw"),
        odsylacze=(Czynnosc("Pobierz PDF", "/op/faktury/pdf"),),
        przepisz=przepisz,
    )


_WYNIK_W_TOKU = WynikWysylki(
    stan=StanWysylki.W_TOKU,
    odbiorca=Odbiorca.KSEF,
    co="fakturę FV/2026/17",
    odswiez="/op/wynik/17",
)
_WYNIK_PRZYJETE = WynikWysylki(
    stan=StanWysylki.PRZYJETE,
    odbiorca=Odbiorca.KSEF,
    co="fakturę FV/2026/17",
    dane=(Para("Numer KSeF", "KSEF-0000-TEST-17", kopiuj="KSEF-0000-TEST-17"),),
    dalej=Czynnosc("Nowa faktura", "/faktury/nowa"),
)
_WYNIK_ODRZUCONE = WynikWysylki(
    stan=StanWysylki.ODRZUCONE,
    odbiorca=Odbiorca.KSEF,
    co="fakturę FV/2026/17",
    powod=OpisOdmowy(
        kod="KSEF-405",
        komunikat="Brakuje daty sprzedaży.",
        co_dalej="Uzupełnij datę sprzedaży i wyślij ponownie.",
        pole="data_sprzedazy",
        przepisy=(),
    ),
    popraw=Czynnosc("Popraw fakturę", "/op/faktury/poprawa"),
)
_WYNIK_NIEZNANE = WynikWysylki(
    stan=StanWysylki.NIEZNANE,
    odbiorca=Odbiorca.KSEF,
    co="fakturę FV/2026/17",
    sprawdz=Czynnosc("Sprawdź stan w KSeF", "/op/faktury/stan"),
)
_WYNIK_NIEWYSLANE = WynikWysylki(
    stan=StanWysylki.NIEWYSLANE,
    odbiorca=Odbiorca.KSEF,
    co="fakturę FV/2026/17",
    powod=OpisOdmowy(
        kod="FAK-12",
        komunikat="Nie ma numeru NIP nabywcy.",
        co_dalej="Uzupełnij nabywcę i sprawdź fakturę jeszcze raz.",
        pole="nabywca",
        przepisy=(),
    ),
    popraw=Czynnosc("Popraw fakturę", "/op/faktury/poprawa"),
)
_WYNIK_BEZ_WYSYLKI = WynikWysylki(
    stan=StanWysylki.BEZ_WYSYLKI,
    odbiorca=Odbiorca.URZAD,
    co="fakturę FV/2026/18",
    dane=(Para("Numer", "FV/2026/18"),),
)

_WYNIKI: tuple[WynikWysylki, ...] = (
    _WYNIK_W_TOKU,
    _WYNIK_PRZYJETE,
    _WYNIK_ODRZUCONE,
    _WYNIK_NIEZNANE,
    _WYNIK_NIEWYSLANE,
    _WYNIK_BEZ_WYSYLKI,
)


def _makro(
    nazwa: str,
    stan: str,
    *argumenty: object,
    rama: Rama = RAMA_FIRMY,
) -> tuple[str, str, Strona]:
    return (f"makro-{nazwa}-{stan}", "wzornik/makro.html", Wzorzec(nazwa, argumenty, rama))


def _strony_makr() -> tuple[tuple[str, str, Strona], ...]:
    slad_prosty = SladWidoku(klucz="vat", nazwa="VAT", wartosc="2 737,00 zł")
    slad_rozwiniety = SladWidoku(
        klucz="vat",
        nazwa="VAT",
        wartosc="2 737,00 zł",
        wzor="23 % z 11 900,00 zł",
        skladniki=(SladWidoku(klucz="netto", nazwa="Netto", wartosc="11 900,00 zł"),),
        przepisy=(
            PrzepisWidoku(
                "art. 86 ust. 1 ustawy o VAT",
                "Treść przepisu w pełnym brzmieniu.",
                "Stan prawny na 01.01.2027",
            ),
        ),
        ustalenia=(UstalenieWidoku("Odliczenie", "2 507,00 zł", "Odliczenie po odpowiedzi."),),
    )
    pasek_glowna = PasekDzialan(
        glowna=_zapis("Przyjmij listopad", "przyjmij-2", "przyjecie"),
        zdanie="Wszystko gotowe.",
        kwoty=(Para("Do zapłaty", "6 783,16 zł"),),
        pozostale=(Czynnosc("Pokaż PDF", "/pdf"),),
    )
    return (
        _makro("ikona", "bez-opisu", "ok", ""),
        _makro("ikona", "z-opisem", "blad", "Błąd"),
        _makro("czynnosci", "odsylacz", (Czynnosc("Pokaż dane", "/dane"),)),
        _makro("czynnosci", "odczyt", (Czynnosc("Odśwież", "/odswiez", RodzajCzynnosci.ODCZYT),)),
        _makro("czynnosci", "zapis", (_zapis("Zapisz", "zapis-1", "formularz-1"),)),
        _makro(
            "czynnosci",
            "zapis-zablokowany",
            (Czynnosc("Zapisz", "/zapisz", RodzajCzynnosci.ZAPIS, powod="Brakuje numeru faktury."),),
        ),
        _makro(
            "czynnosci",
            "pobranie",
            (Czynnosc("Pobierz XML", "/xml", RodzajCzynnosci.POBRANIE, pola=(("format", "xml"),)),),
        ),
        _makro("czynnosci", "druk", (Czynnosc("Drukuj", "", RodzajCzynnosci.DRUK),)),
        _makro("wyniki", "trafienia", (Czynnosc("Faktura FV/2026/16", "/faktury/16"), Czynnosc("Kontrahent Alfa", "/kontrahenci/1"), Czynnosc("Zakup biuro", "/zakupy/9"))),
        _makro("wyniki", "brak", ()),
        _makro("akapit", "zwykly", "Zwykły akapit bez znaczników."),
        _makro("odsylacz", "logowanie", "Wróć do logowania", "/logowanie"),
        _makro("pole_tekstu", "zwykle", "nazwa", "nazwa", "Nazwa", "Projekt strony", "text", "", "", "", False),
        _makro("pole_tekstu", "haslo", "haslo", "haslo", "Hasło", "", "password", "current-password", "", "", True),
        _makro("karta", "z-sekcja", "naglowek-karty", "Karta uwierzytelniania", "sekcja-karty", "Treść karty."),
        _makro("przycisk_passkey", "logowanie", "Zaloguj kluczem dostępu", "logowanie", "/logowanie/passkey/opcje", "/logowanie/passkey"),
        _makro("kod_qr", "svg", Markup('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"></svg>')),
        _makro("kody_zapasowe", "dwa", ("abcde-fghij", "klmno-pqrst")),
        _makro("klucz_reczny", "tekst", "ABCD EFGH IJKL"),
        _makro("czynnosci", "skrot", (Czynnosc("Nowa faktura", "/faktury/nowa", skrot="N"),)),
        _makro("czynnosci", "zablokowana", (Czynnosc("Zaksięguj", "/ksiegi", powod="Najpierw wybierz konto."),)),
        _makro(
            "czynnosci",
            "tylko-odczyt",
            (_zapis("Zapisz", "zapis-2", "formularz-2"), Czynnosc("Wróć", "/wroc")),
            rama=RAMA_TYLKO_ODCZYT,
        ),
        _makro("naglowek", "z-czynnoscia", "Zakupy", "2 z 19 zakupów czekają na Ciebie.", Czynnosc("+ Dodaj zakup", "/zakupy/nowy", skrot="N")),
        _makro("naglowek", "sam-tytul", "Ustawienia", "", None),
        _makro("pasek", "glowna", pasek_glowna),
        _makro(
            "pasek",
            "powod-blokady",
            PasekDzialan(glowna=None, zdanie="Zostały 3 pozycje.", powod_blokady="Przyjęcie czeka na odpowiedź."),
        ),
        _makro(
            "pasek",
            "wiecej",
            PasekDzialan(
                glowna=_zapis("Przyjmij listopad", "przyjmij-3", "przyjecie"),
                pozostale=(Czynnosc("A", "/a"), Czynnosc("B", "/b"), Czynnosc("C", "/c")),
            ),
        ),
        _makro(
            "pasek",
            "tylko-odczyt",
            PasekDzialan(
                glowna=_zapis("Przyjmij listopad", "przyjmij-4", "przyjecie"),
                powod_blokady="Okres jest zamknięty.",
            ),
            rama=RAMA_TYLKO_ODCZYT,
        ),
        _makro("komunikat", "zwykly", Komunikat(Ton.ZWYKLY, "Zapisano wpłatę 1 926,76 zł.")),
        _makro(
            "komunikat",
            "uwaga",
            Komunikat(Ton.UWAGA, "Brakuje daty sprzedaży.", "Uzupełnij datę, zanim wyślesz."),
        ),
        _makro(
            "komunikat",
            "blad",
            Komunikat(
                Ton.BLAD,
                "Nie zapisano. Od przygotowania zmieniły się dane.",
                "Obejrzyj wersję 3 i przyjmij ją.",
                czynnosc=Czynnosc("Wróć do listy", "/lista"),
                kod="409",
                przepisy=(
                    PrzepisWidoku(
                        "art. 106e ust. 1 ustawy o VAT",
                        "Treść przepisu w pełnym brzmieniu.",
                        "Stan prawny na 01.01.2027",
                    ),
                ),
                pola=(Brak("Data sprzedaży", "data_sprzedazy"),),
            ),
        ),
        _makro("pusto", "z-czynnoscia", Pusto("Nie ma jeszcze faktur.", Czynnosc("Nowa faktura", "/faktury/nowa"))),
        _makro("pusto", "bez-czynnosci", Pusto("Żadna faktura nie pasuje do »test«.")),
        _makro("laduje", "z-adresem", "Liczę listopad.", "/miesiac/stan"),
        _makro("laduje", "bez-adresu", "Wysyłam JPK_V7M. Możesz zamknąć tę stronę.", ""),
        _makro(
            "pary",
            "dawniej-kopiuj",
            (Para("Do zapłaty", "1 926,76 zł", dawniej="1 900,00 zł", kopiuj="1926,76", adres="/platnosci"),),
        ),
        _makro("pary", "dwie-linie", (Para("Adres", "Jan Kowalski\nul. Długa 1"),)),
        _makro("tabela_pol", "zwykla", _POZYCJE_FAKTURY, "/op/faktury/wystaw/formularz"),
        _makro("tabela_pol", "blad", _TABELA_POL_BLAD, "/op/faktury/wystaw/formularz"),
        _makro(
            "podsumowanie",
            "razem",
            Podsumowanie(
                tytul="Razem",
                kwoty=(
                    Para("Netto", "1 500,00 zł"),
                    Para("VAT 23 %", "345,00 zł"),
                    Para("Do zapłaty", "1 845,00 zł"),
                ),
                braki=(Brak("Data sprzedaży", "data_sprzedazy"),),
                zdanie="Sumy oddaje usługa.",
            ),
        ),
        _makro("pole", "tekst", Pole("nazwa", "Nazwa", RodzajPola.TEKST, "Projekt strony"), ""),
        _makro("pole", "dlugi-tekst", Pole("uwagi", "Uwagi", RodzajPola.DLUGI_TEKST, "Bez uwag."), ""),
        _makro("pole", "data", Pole("data", "Data wystawienia", RodzajPola.DATA, "16.11.2026"), ""),
        _makro("pole", "miesiac", Pole("okres", "Miesiąc", RodzajPola.MIESIAC, "2026-11"), ""),
        _makro("pole", "kwota", Pole("cena", "Cena netto", RodzajPola.KWOTA, "1 000,00"), ""),
        _makro("pole", "liczba", Pole("ilosc", "Ilość", RodzajPola.LICZBA, "2"), ""),
        _makro(
            "pole",
            "wybor",
            Pole(
                "zakup",
                "Czy to wydatek firmowy?",
                RodzajPola.WYBOR,
                wybory=(("tak", "Tak, w całości"), ("nie", "Nie, prywatny")),
                wybrane="tak",
            ),
            "",
        ),
        _makro(
            "pole",
            "lista",
            Pole("stawka", "Stawka", RodzajPola.LISTA, "23", wybory=_STAWKI, wybrane="23"),
            "",
        ),
        _makro("pole", "tak-nie", Pole("szkic", "Zapisać szkic?", RodzajPola.TAK_NIE, "tak"), ""),
        _makro("pole", "plik", Pole("plik", "Plik XML", RodzajPola.PLIK), ""),
        _makro(
            "pole",
            "podpowiedz",
            Pole(
                "nabywca",
                "Nabywca",
                RodzajPola.PODPOWIEDZ,
                "Kancelaria",
                podpowiedz="Nazwa podpowiada z kartoteki.",
                klucz_wyboru="nabywca.wybor",
                wybory=(("1", "Kancelaria Testowa sp.k."),),
                wybrane="1",
            ),
            "",
        ),
        _makro(
            "pole",
            "blad-opcjonalne",
            Pole("notatka", "Notatka", RodzajPola.DLUGI_TEKST, opcjonalne=True, blad="Notatka jest za długa."),
            "",
        ),
        _makro(
            "pole",
            "odswieza",
            Pole("stawka", "Stawka", RodzajPola.LISTA, "23", wybory=_STAWKI, wybrane="23", odswieza=True),
            "/op/przelicz",
        ),
        _makro(
            "braki",
            "z-polami",
            (Brak("Data sprzedaży", "data_sprzedazy"), Brak("Nabywca", "nabywca")),
        ),
        _makro("braki", "puste", ()),
        _makro("formularz", "zwykly", _formularz_faktury(przycisk=True)),
        _makro(
            "formularz",
            "zablokowany",
            Formularz(
                id="zablokowany",
                zapis=Czynnosc("Zapisz", "/zapisz", RodzajCzynnosci.ZAPIS, powod="Okres jest zamknięty."),
                czesci=(Sekcja("Dane", (Pole("nazwa", "Nazwa", RodzajPola.TEKST, "Projekt"),)),),
            ),
        ),
        _makro(
            "formularz",
            "zgoda-z-bledem",
            Formularz(
                id="zgoda",
                zapis=_zapis("Sprawdź fakturę", "wystaw-2", "zgoda"),
                czesci=(_NABYWCA,),
                zgody=(
                    WymaganaZgoda(
                        klucz="ryzyko",
                        ostrzezenie="Nabywca z listy pracodawców",
                        tresc="Zaznacz, jeśli nabywca jest na tej liście.",
                        przepisy=(
                            PrzepisWidoku(
                                "art. 9a ust. 3 ustawy o PIT",
                                "Treść przepisu w pełnym brzmieniu.",
                                "Stan prawny na 01.01.2027",
                            ),
                        ),
                        blad="Zaznacz zgodę, żeby sprawdzić fakturę.",
                    ),
                ),
                przycisk=False,
            ),
        ),
        _makro(
            "formularz",
            "szkic",
            Formularz(
                id="szkic",
                zapis=_zapis("Sprawdź fakturę", "wystaw-3", "szkic"),
                czesci=(_NABYWCA,),
                szkic=Szkic(
                    adres="/op/szkic",
                    id_polecenia="szkic-1",
                    pola=(("nabywca", "Kancelaria"),),
                    zdanie="Szkic zapisany o 11:42.",
                ),
            ),
        ),
        _makro("panel", "z-zamknieciem", "Sklep Testowy", "/zakupy", (Para("Data", "14.11.2026"),)),
        _makro("panel", "bez-zamkniecia", "Sklep Testowy", "", (Para("Data", "14.11.2026"),)),
        _makro("czesc", "ujecie", "Ujęcie w księdze", (Para("Konto", "401"),)),
        _makro("czesci_formularza", "z-czescia", "", "Ujęcie w księdze", (Para("Konto", "401"),)),
        _makro("formularz_prosty", "zwykly", "/op/przyklad", "Zapisz", False, (), Pole("nazwa", "Nazwa", RodzajPola.TEKST, "Projekt")),
        _makro("formularz_prosty", "hx-ukryte", "/pierwsze-uruchomienie", "Dodaj firmę", True, (("droga", "istniejacy"),), Pole("config", "Ścieżka do config.toml", RodzajPola.TEKST, "")),
        _makro("droga", "zwykla", "droga-przyklad", "Przykładowa droga", "Jedno zdanie o drodze.", Pole("nazwa", "Nazwa", RodzajPola.TEKST, "Projekt")),
        _makro("lista_przyciskow", "firmy", (PozycjaWyboru("Sklep Testowy", "/firmy/1/otworz", "NIP 1234563218. Księgi w nowym programie."),)),
        _makro(
            "lista_przyciskow",
            "rodzaje-firm",
            (
                PozycjaWyboru("Sklep Testowy", "/firmy/1/otworz", "NIP 1234563218. Zwolnienie z VAT."),
                PozycjaWyboru("Usługi Testowe", "/firmy/2/otworz", "NIP 7777777777. Ryczałt od przychodów ewidencjonowanych."),
                PozycjaWyboru("Test Spółka z o.o.", "/firmy/3/otworz", "NIP 7777777777. Spółka z o.o., CIT w szczegółach."),
            ),
        ),
        _makro("naglowek", "dluga-nazwa-firmy", "Ustawienia", "", None, rama=RAMA_DLUGA_NAZWA),
        _makro("kwota_glowna", "ze-zdaniem", _SLAD_ZOBOWIAZAN, "Bez 3 pozycji, które czekają na Ciebie."),
        _makro("kwota_glowna", "bez-zdania", _SLAD_ZOBOWIAZAN, ""),
        _makro("slad", "prosty", slad_prosty),
        _makro("slad", "z-rozwinieciem", slad_rozwiniety),
        _makro("warianty", "z-odmowa", _WARIANTY),
        _makro("zastrzezenie", "stan-prawny", date(2026, 12, 15)),
        _makro("potwierdzenie", "zwykle", _potwierdzenie(_zapis("Wyślij fakturę do KSeF", "wyslij-1", "wyslij"))),
        _makro(
            "potwierdzenie",
            "przepisz",
            _potwierdzenie(_zapis("Wyślij fakturę do KSeF", "wyslij-2", "wyslij"), "FV/2026/17"),
        ),
        _makro(
            "potwierdzenie",
            "zablokowane",
            _potwierdzenie(Czynnosc("Wyślij fakturę do KSeF", "/op/faktury/wyslij", RodzajCzynnosci.ZAPIS, powod="Brakuje daty sprzedaży.")),
        ),
        _makro("wynik_wysylki", "w-toku", _WYNIK_W_TOKU),
        _makro("wynik_wysylki", "przyjete", _WYNIK_PRZYJETE),
        _makro("wynik_wysylki", "odrzucone", _WYNIK_ODRZUCONE),
        _makro("wynik_wysylki", "nieznane", _WYNIK_NIEZNANE),
        _makro("wynik_wysylki", "niewyslane", _WYNIK_NIEWYSLANE),
        _makro("wynik_wysylki", "bez-wysylki", _WYNIK_BEZ_WYSYLKI),
        _makro("tabela", "z-filtrami", _TABELA_FAKTUR),
        _makro("tabela", "pusta", _TABELA_PUSTA),
        _makro("tabela", "grupy", _TABELA_GRUP),
        _makro("tabela", "zgody", _TABELA_ZGOD),
        _makro("zestawienie", "z-suma", _ZESTAWIENIE),
        _makro(
            "zestawienie",
            "pusta",
            Zestawienie(id="pusty", podpis="Pusty rejestr", kolumny=_ZESTAWIENIE.kolumny, wiersze=(), pusto=Pusto("Rejestr jest pusty.")),
        ),
        _makro("szukanie_firm", "z-wartoscia", "Alfa"),
        _makro(
            "lista_firm",
            "otwarta",
            (
                {"adres": "/firmy/1", "etykieta": "Alfa sp. z o.o.", "nip": "1234567890", "stan": "w programie", "otwarta": True},
                {"adres": "/firmy/2", "etykieta": "Beta", "nip": "0987654321", "stan": "zamknięta", "otwarta": False},
            ),
        ),
        _makro("zdanie_tekstu", "zwykly", "Wersja 2.0.0"),
        _makro("pole_wyboru", "z-odpowiedziami", "odpowiedz-1", "odpowiedz-1", "Odpowiedź", ("Tak", "Nie")),
        _makro("lista_punktow", "punkty", ("Zmiana pierwsza", "Zmiana druga"), False, False),
        _makro("lista_punktow", "polecenia", ("ksiegi-nowe", "przelacz-ksiegi"), True, True),
        _makro(
            "wiecej_grupa",
            "z-powodem",
            GrupaMenu("Dane", (PozycjaMenu("Firmy", "/firmy", czeka="2"), PozycjaMenu("Kopia", "", powod="Tylko do odczytu."))),
        ),
        _makro(
            "motyw",
            "zmiana",
            (
                {"kod": "SYSTEMOWY", "nazwa": "Według systemu", "zaznaczony": True},
                {"kod": "JASNY", "nazwa": "Jasny", "zaznaczony": False},
                {"kod": "CIEMNY", "nazwa": "Ciemny", "zaznaczony": False},
            ),
            "/wiecej/motyw",
            "0123456789abcdef0123456789abcdef",
        ),
    )


def _strony_ekranow() -> tuple[tuple[str, str, Strona], ...]:
    wybrany_zakup = Wybrany(
        tytul="Test GmbH",
        dane=(Para("Data", "12.11.2026"), Para("Kwota", "500,00 €")),
        formularze=(
            Formularz(
                id="kurs",
                zapis=_zapis("Zapisz kurs", "kurs-1", "kurs"),
                czesci=(Sekcja("Kurs waluty", (Pole("kurs", "Kurs", RodzajPola.LICZBA, "4,2750"),)),),
                przycisk=False,
            ),
        ),
        czynnosci=(Czynnosc("Nie księguję", "/zakupy/r88/nie"),),
    )
    zakupy = EkranZakupy(
        zdanie="2 z 19 zakupów czekają na Ciebie.",
        dodaj=Czynnosc("+ Dodaj zakup", "/zakupy/nowy", skrot="N"),
        lista=_TABELA_GRUP,
        adres_listy="/zakupy",
        dzialania=PasekDzialan(
            glowna=_zapis("Zapisz kurs", "kurs-1", "kurs"),
            zdanie="1 zakup czeka na kurs.",
        ),
        wybrany=wybrany_zakup,
    )
    sprzedaz = EkranSprzedaz(
        zdanie="6 faktur w listopadzie. Jedna po terminie zapłaty.",
        dodaj=Czynnosc("+ Nowa faktura", "/faktury/nowa", skrot="N"),
        lista=_TABELA_FAKTUR,
        adres_listy="/faktury",
        wybrany=Wybrany(
            tytul="FV/2026/15",
            dane=(Para("Sposób wystawienia", "zwykły"), Para("KSeF", "przyjęta", kopiuj="KSEF-0000-TEST-15")),
            czynnosci=(Czynnosc("Pobierz PDF", "/faktury/15/pdf"), Czynnosc("Skoryguj", "/faktury/15/korekta")),
        ),
    )
    nowa_faktura = EkranNowaFaktura(
        zdanie="Numer nada program przy wysyłce.",
        faktura=_formularz_faktury(przycisk=False),
        razem=Podsumowanie(
            tytul="Razem",
            kwoty=(
                Para("Netto", "1 500,00 zł"),
                Para("VAT 23 %", "345,00 zł"),
                Para("Do zapłaty", "1 845,00 zł"),
            ),
            braki=(Brak("Data sprzedaży", "data_sprzedazy"),),
        ),
        dzialania=PasekDzialan(
            glowna=_zapis("Sprawdź fakturę", "wystaw-1", "faktura"),
            zdanie="Szkic zapisany o 11:42.",
        ),
    )
    miesiac = EkranMiesiac(
        zdanie="Przygotowane 32 pozycje. 3 czekają na Ciebie.",
        kwota=_SLAD_ZOBOWIAZAN,
        zdanie_kwoty="Bez 3 pozycji, które czekają na Ciebie.",
        zobowiazania=_ZOBOWIAZANIA,
        pozycje=_POZYCJE_MIESIACA,
        adres_listy="/miesiac",
        dzialania=PasekDzialan(
            glowna=_zapis("Przyjmij 29 gotowych pozycji", "przyjmij-1", "przyjecie"),
            zdanie="3 pozycje zostaną do odpowiedzi.",
            kwoty=(Para("VAT", "2 737,00 zł"),),
            pozostale=(Czynnosc("Pobierz JPK_V7M", "/jpk"),),
        ),
        wybrany=_WYBRANY_MIESIAC,
    )
    sprawdz = EkranSprawdz(
        potwierdzenie=_potwierdzenie(
            _zapis("Wyślij fakturę do KSeF", "wyslij-1", "wyslij"),
        ),
    )
    wyniki = tuple(
        (f"ekran-wynik-{wynik.stan.name.lower()}", "wynik_wysylki.html", EkranWynik("Wynik wysyłki", wynik))
        for wynik in _WYNIKI
    )
    return (
        ("ekran-zakupy", "wzornik/zakupy.html", zakupy),
        ("ekran-sprzedaz", "wzornik/sprzedaz.html", sprzedaz),
        ("ekran-nowa-faktura", "wzornik/nowa_faktura.html", nowa_faktura),
        ("ekran-miesiac", "wzornik/miesiac.html", miesiac),
        ("ekran-sprawdz", "potwierdzenie.html", sprawdz),
        *wyniki,
    )


def strony() -> tuple[tuple[str, str, Strona], ...]:
    # Nazwa strony to nazwa pliku wyniku, a szablon jest względny wobec szablony/
    return _strony_makr() + _strony_ekranow()


# Odwołania do `/statyczne/` w HTML i w `url(...)` arkuszy stają się względne, bo strony leżą w katalogu wyniku obok kopii plików
_STATYCZNE_W_HTML = re.compile(r'(["\'])/statyczne/')
_STATYCZNE_W_CSS = re.compile(r'url\((["\']?)/statyczne/')


def _kopiuj_statyczne(katalog: Path) -> None:
    cel = katalog / "statyczne"
    shutil.copytree(KATALOG_STATYCZNY, cel, dirs_exist_ok=True)
    for arkusz in cel.rglob("*.css"):
        tekst = arkusz.read_text(encoding="utf-8")
        arkusz.write_text(_STATYCZNE_W_CSS.sub(r"url(\1", tekst), encoding="utf-8", newline="\n")


def zapisz(katalog: Path) -> tuple[Path, ...]:
    # Jeden token wystarcza, bo wzornik nie wysyła żadnego formularza
    srodowisko = zbuduj_srodowisko(lambda: "token-wzornika")
    katalog.mkdir(parents=True, exist_ok=True)
    _kopiuj_statyczne(katalog)
    pliki: list[Path] = []
    for nazwa, szablon, dane in strony():
        html = srodowisko.get_template(szablon).render(rama=dane.rama, e=dane)
        html = _STATYCZNE_W_HTML.sub(r"\1statyczne/", html)
        plik = katalog / f"{nazwa}.html"
        plik.write_text(html, encoding="utf-8", newline="\n")
        pliki.append(plik)
    return tuple(pliki)


if __name__ == "__main__":
    for plik in zapisz(Path(sys.argv[1])):
        print(plik)
