"""Przykłady operacji kursu do VAT i pojazdów VAT dla wspólnego testu wejść.

Dane są fikcyjne. Zasada z podatku dochodowego wiąże co najmniej 12 kolejnych miesięcy, licząc od miesiąca wyboru
(art. 31a ust. 2b ustawy o VAT). Wybrana 1 stycznia 2027 r. nie może zostać zmieniona przed 1 stycznia 2028 r.
Zmiana na zasadę z podatku dochodowego działa od pierwszego dnia miesiąca wniosku. Pojazd bez faktury zakupu nie zmienia przeznaczenia.
U czynnego podatnika zmiana samochodu z fakturą zakupu na firmowe daje korektę K_44 w wysokości 570 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji
from eliczydlo.moduly.vat import usluga_pojazd, usluga_rejestracja, usluga_wpis
from eliczydlo.moduly.vat.dane import ZmianaStatusu
from eliczydlo.moduly.vat.dane_kurs import KLUCZ_ZASADY, ZasadaKursu, ZmienionaZasada
from eliczydlo.moduly.vat.dane_pojazd import ListaPojazdow, PodstawaPelnego, WynikZapisuPojazdu, ZapiszPojazd
from eliczydlo.moduly.vat.dane_wpis import NowyWpis, PrawoOdliczenia, RodzajWpisu
from eliczydlo.moduly.vat.podstawy import VAT_90B_1, VAT_90B_6
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie
from eliczydlo.silnik.transakcja import transakcja
from tests.moduly.faktury import fabryka_faktur as fab
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zasada kursu i lista pojazdów zaczynają puste, więc przykład nie przygotowuje stanu."""


def _zasada_dochodowa_od_2027(k: Kontekst) -> None:
    """Firma wybrała zasady z podatku dochodowego od 1 stycznia 2027 r., więc rezygnacja w czerwcu jest za wcześnie."""
    rdzen_usluga_zapisy.zmien_ustawienie(k, KLUCZ_ZASADY, "podatek_dochodowy", date(2027, 1, 1))


def _pojazd_bez_zakupu(k: Kontekst) -> None:
    """Jeden czynny samochód bez faktury zakupu w ewidencji VAT, na nim działa przykład zmiany przeznaczenia."""
    usluga_pojazd.zapisz_pojazd(
        k,
        ZapiszPojazd(
            nr_rejestracyjny="WA12345",
            nazwa="Skoda Octavia",
            prywatny=False,
            podstawa=PodstawaPelnego.BRAK,
            pierwszy_wydatek=None,
        ),
    )


def _firma_czynna_z_zakupem(k: Kontekst) -> None:
    """Firma czynna w VAT od 1 stycznia 2027 r. i samochód 1 z fakturą zakupu z marca 2027 r. z fabryki faktur."""
    usluga_rejestracja.zmien_status_vat(
        k,
        ZmianaStatusu(
            status=StatusRejestracji.CZYNNY,
            od=date(2027, 1, 1),
            czestotliwosc=Czestotliwosc.MIESIECZNA,
            podstawa="przykład zmiany przeznaczenia pojazdu",
        ),
    )
    usluga_pojazd.zapisz_pojazd(
        k,
        ZapiszPojazd(
            nr_rejestracyjny="WA12345",
            nazwa="Skoda Octavia",
            prywatny=False,
            podstawa=PodstawaPelnego.BRAK,
            pierwszy_wydatek=None,
        ),
    )
    okres = Okres.miesiac(2027, 3)
    faktura = fab.zakup(k.conn, numer="FV-1", data_wystawienia=okres.od)
    # Zakup pojazdu łączy się z pojazdem wierszem `nabycie`, tak jak w teście pojazdów.
    k.conn.execute(
        "INSERT INTO vat_pojazd_faktura (pojazd_id, faktura_zakupu_id, rodzaj_wiersza, udzial, utworzono) "
        "VALUES (?, ?, 'nabycie', ?, ?)",
        (1, faktura, "0.5", "2027-03-01T00:00:00Z"),
    )
    wpis = NowyWpis(
        rodzaj=RodzajWpisu.ZAKUP,
        okres=okres,
        dowod="FV-1",
        data_wystawienia=okres.od,
        data_sprzedazy=None,
        data_obowiazku=okres.od,
        data_wplywu=None,
        nr_ksef=None,
        off=False,
        bfk=False,
        typ_dokumentu=None,
        faktura_sprzedazy_id=None,
        faktura_zakupu_id=faktura,
        kraj=None,
        nr_kontrahenta=None,
        nazwa_kontrahenta=None,
        waluta="PLN",
        kwota_wal=None,
        kurs=None,
        tabela_nbp=None,
        stawka=Decimal("0.23"),
        wartosc=Decimal("80000.00"),
        ilosc=None,
        opis=None,
        prawo_do_odliczenia=PrawoOdliczenia.PELNE,
        proporcja=None,
        srodek_trwaly=True,
        podatek_dokumentu=Decimal("1200.00"),
        udzial_pojazdu=Decimal("0.5"),
        kasowa=False,
        nabywca_czynny=None,
        tp=False,
        powod_braku_vat=None,
        data_powrotu=None,
        call_off_id=None,
        wylaczenie_id=None,
        kwoty=(),
        oznaczenia=(),
    )
    with transakcja(k.conn):
        usluga_wpis.dodaj_wpis(k, wpis)


def _firma_czynna(k: Kontekst) -> None:
    """Firma czynna w VAT od 1 stycznia 2027 r., więc korekta za czerwiec 2027 r. ma podstawę do obliczenia."""
    usluga_rejestracja.zmien_status_vat(
        k,
        ZmianaStatusu(
            status=StatusRejestracji.CZYNNY,
            od=date(2027, 1, 1),
            czestotliwosc=Czestotliwosc.MIESIECZNA,
            podstawa="przykład korekty po zmianie przeznaczenia pojazdu",
        ),
    )


# Zmiana samochodu 1 na firmowe w czerwcu 2027 r.: od czerwca zostaje 57 z 60 miesięcy okresu korekty
# (art. 90b ust. 1 i 4), udział rośnie z 50 % do 100 %, proporcja 100 %. Korekta to 1200 × 0,5 × 1 × 57 ÷ 60 = 570 zł.
# Miesiąc nabycia jest pierwszy, więc przed zmianą są 3 miesiące: marzec, kwiecień i maj. Wartość 60 000 zł
# jest ponad 15 000 zł, więc okres to 60 miesięcy.
_PODSTAWA_90B_1_PKT_2 = Podstawa(eli="DU/2004/535", jednostka="art. 90b ust. 1 pkt 2")
_PODSTAWA_90B_4 = Podstawa(eli="DU/2004/535", jednostka="art. 90b ust. 4")
_PODSTAWA_90B_5 = Podstawa(eli="DU/2004/535", jednostka="art. 90b ust. 5")
_WARTOSC_POCZATKOWA = Kwota(
    klucz="wartosc_poczatkowa",
    nazwa="Wartość początkowa pojazdu",
    wartosc=Decimal("60000"),
    jednostka=Jednostka.ZL,
    wzor="60 000,00 zł",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
_PROG_SRODKA = Kwota(
    klucz="vat.korekta_prog_srodka",
    nazwa="Próg wartości początkowej środka, od którego obowiązuje korekta VAT",
    wartosc=Decimal("15000"),
    jednostka=Jednostka.ZL,
    wzor="z przepisu, obowiązuje od 16.05.2025",
    skladniki=(),
    przepisy=(Podstawa(eli="DU/2004/535", jednostka="art. 91 ust. 7a"),),
    zaokraglenie=None,
)
_NUMER_MIESIACA = Kwota(
    klucz="numer_miesiaca",
    nazwa="Numer miesiąca zmiany",
    wartosc=Decimal(4),
    jednostka=Jednostka.MIESIACE,
    wzor="4 miesiące",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
_LIMIT_MIESIECY = Kwota(
    klucz="limit_miesiecy",
    nazwa="Okres korekty odliczenia z pojazdu w miesiącach",
    wartosc=Decimal("60"),
    jednostka=Jednostka.MIESIACE,
    wzor="z przepisu, obowiązuje od 26.08.2026",
    skladniki=(),
    przepisy=(Podstawa(eli="DU/2004/535", jednostka="art. 90b ust. 1"),),
    zaokraglenie=None,
)
_OKRES_ROZLICZENIA = Kwota(
    klucz="okres_rozliczenia",
    nazwa="Okres korekty odliczenia z pojazdu w miesiącach",
    wartosc=Decimal("60"),
    jednostka=Jednostka.MIESIACE,
    wzor="z przepisu, obowiązuje od 26.08.2026",
    skladniki=(),
    przepisy=(Podstawa(eli="DU/2004/535", jednostka="art. 90b ust. 1"),),
    zaokraglenie=None,
)
_PRZED_ZMIANA = Kwota(
    klucz="miesiace_przed_zmiana",
    nazwa="Miesiące przed zmianą",
    wartosc=Decimal(3),
    jednostka=Jednostka.MIESIACE,
    wzor="3 miesiące",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
_POZOSTALE = Kwota(
    klucz="pozostale",
    nazwa="Pozostałe miesiące okresu",
    wartosc=Decimal("57"),
    jednostka=Jednostka.MIESIACE,
    wzor="60 miesięcy − 3 miesiące",
    skladniki=(_OKRES_ROZLICZENIA, _PRZED_ZMIANA),
    przepisy=(_PODSTAWA_90B_4,),
    zaokraglenie=None,
)
_UDZIAL_PRZED = Kwota(
    klucz="udzial_przed",
    nazwa="Udział przed zmianą",
    wartosc=Decimal("0.5"),
    jednostka=Jednostka.ULAMEK,
    wzor="50 %",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
_UDZIAL_PO = Kwota(
    klucz="udzial_po",
    nazwa="Udział po zmianie",
    wartosc=Decimal(1),
    jednostka=Jednostka.ULAMEK,
    wzor="100 %",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
_ROZNICA_UDZIALOW = Kwota(
    klucz="roznica_udzialow",
    nazwa="Zmiana udziału",
    wartosc=Decimal("0.5"),
    jednostka=Jednostka.ULAMEK,
    wzor="100 % − 50 %",
    skladniki=(_UDZIAL_PO, _UDZIAL_PRZED),
    przepisy=(_PODSTAWA_90B_1_PKT_2,),
    zaokraglenie=None,
)
_PROPORCJA = Kwota(
    klucz="proporcja",
    nazwa="Proporcja z odliczenia",
    wartosc=Decimal("1"),
    jednostka=Jednostka.ULAMEK,
    wzor="100 %",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
_PODATEK = Kwota(
    klucz="podatek",
    nazwa="Podatek naliczony z zakupu",
    wartosc=Decimal("1200"),
    jednostka=Jednostka.ZL,
    wzor="1 200,00 zł",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
_PODATEK_ZMIANY = Kwota(
    klucz="podatek_zmiany",
    nazwa="Podatek razem ze zmianą udziału",
    wartosc=Decimal("600.0"),
    jednostka=Jednostka.ZL,
    wzor="1 200,00 zł × 50 % × 100 %",
    skladniki=(_PODATEK, _ROZNICA_UDZIALOW, _PROPORCJA),
    przepisy=(_PODSTAWA_90B_5,),
    zaokraglenie=None,
)
_KOREKTA_SUROWA = Kwota(
    klucz="korekta_surowa",
    nazwa="Korekta przed zaokrągleniem",
    wartosc=Decimal("570.0"),
    jednostka=Jednostka.ZL,
    wzor="600,00 zł × 57 miesięcy ÷ 60 miesięcy",
    skladniki=(_PODATEK_ZMIANY, _POZOSTALE, _OKRES_ROZLICZENIA),
    przepisy=(VAT_90B_1,),
    zaokraglenie=None,
)
_KOREKTA = Kwota(
    klucz="korekta",
    nazwa="Korekta podatku",
    wartosc=Decimal("570.00"),
    jednostka=Jednostka.ZL,
    wzor="zaokrąglenie do groszy z 570,00 zł",
    skladniki=(_KOREKTA_SUROWA,),
    przepisy=(VAT_90B_1,),
    zaokraglenie=Zaokraglenie.GROSZ_OD_POLOWY,
)
OBLICZENIE_KOREKTY = Obliczenie(
    regula="vat.korekta_pojazd:korekta_pojazd",
    dzien=date(2027, 6, 30),
    kwoty=(
        _NUMER_MIESIACA,
        _WARTOSC_POCZATKOWA,
        _PROG_SRODKA,
        _LIMIT_MIESIECY,
        _OKRES_ROZLICZENIA,
        _PRZED_ZMIANA,
        _POZOSTALE,
        _UDZIAL_PRZED,
        _UDZIAL_PO,
        _ROZNICA_UDZIALOW,
        _PROPORCJA,
        _PODATEK,
        _PODATEK_ZMIANY,
        _KOREKTA_SUROWA,
        _KOREKTA,
    ),
    ustalenia=(
        Ustalenie(
            klucz="wartosc_do_progu",
            nazwa="Wartość początkowa do 15 000 zł",
            wartosc=False,
            opis="60 000,00 zł ≤ 15 000,00 zł",
            przepisy=(VAT_90B_6,),
            skladniki=(_WARTOSC_POCZATKOWA, _PROG_SRODKA),
        ),
        Ustalenie(
            klucz="po_limicie",
            nazwa="Zmiana po końcu okresu korekty",
            wartosc=False,
            opis="4 miesiące > 60 miesięcy",
            przepisy=(VAT_90B_1,),
            skladniki=(_NUMER_MIESIACA, _LIMIT_MIESIECY),
        ),
    ),
    wyniki=("numer_miesiaca", "pozostale", "korekta"),
)


PRZYKLADY_KURS_POJAZD: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.kurs_zasada_zmien",
        opis="Zasada NBP na wniosek z 1 czerwca 2027 r. na zasady z podatku dochodowego: obowiązuje od pierwszego dnia miesiąca wniosku.",
        przygotuj=_bez_stanu,
        teksty=(("zasada", "PODATEK_DOCHODOWY"), ("wniosek", "2027-06-01")),
        wynik=ZmienionaZasada(
            zasada=ZasadaKursu.PODATEK_DOCHODOWY,
            obowiazuje_od=date(2027, 6, 1),
            najwczesniejsza_zmiana=None,
        ),
    ),
    PrzykladOperacji(
        klucz="vat.kurs_zasada_zmien",
        opis="Rezygnacja z zasad z podatku dochodowego wybranych 1 stycznia 2027 r. na wniosek z 1 czerwca 2027 r.: "
        "odmowa, zasada wiąże 12 miesięcy, najwcześniej od 1 stycznia 2028 r.",
        przygotuj=_zasada_dochodowa_od_2027,
        teksty=(("zasada", "NBP"), ("wniosek", "2027-06-01")),
        wynik=None,
        kod_odmowy="vat.kurs_zasada_wiaze",
    ),
    PrzykladOperacji(
        klucz="vat.pojazdy",
        opis="Firma bez samochodów w ewidencji VAT na 1 stycznia 2027 r.: lista jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2027-01-01"),),
        wynik=ListaPojazdow(wiersze=()),
    ),
    PrzykladOperacji(
        klucz="vat.pojazd_zmiana",
        opis="Zmiana przeznaczenia samochodu 1 na firmowe, gdy nie zapisano jego faktury zakupu: odmowa.",
        przygotuj=_pojazd_bez_zakupu,
        teksty=(
            ("pojazd_id", "1"),
            ("zmiana", "NA_FIRMOWE"),
            ("dzien", "2027-03-01"),
            ("wartosc_poczatkowa", "60000.00"),
        ),
        wynik=None,
        kod_odmowy="vat.pojazd_bez_zakupu",
    ),
    PrzykladOperacji(
        klucz="vat.pojazd_zmiana",
        opis=(
            "Zmiana samochodu 1 na firmowe 1 czerwca 2027 r. u czynnego podatnika z fakturą zakupu z marca 2027 r. "
            "i wartością 60 000 zł: zapisana zmiana numer 1, korekta K_44 570 zł."
        ),
        przygotuj=_firma_czynna_z_zakupem,
        teksty=(
            ("pojazd_id", "1"),
            ("zmiana", "NA_FIRMOWE"),
            ("dzien", "2027-06-01"),
            ("wartosc_poczatkowa", "60000.00"),
        ),
        wynik=WynikZapisuPojazdu(id=1, zdanie="Zapisano zmianę przeznaczenia pojazdu i korektę K_44."),
    ),
    PrzykladOperacji(
        klucz="vat.korekta_pojazdu_policz",
        opis="Korekta po zmianie samochodu na firmowe u firmy zwolnionej z VAT: odmowa, dotyczy czynnego podatnika.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zmiana", "NA_FIRMOWE"),
            ("podatek", "1200.00"),
            ("wartosc_poczatkowa", "60000.00"),
            ("miesiac_nabycia", "2027-03-01"),
            ("miesiac_zmiany", "2027-06-01"),
            ("udzial_przed", "0.50"),
            ("proporcja", "1.00"),
        ),
        wynik=None,
        kod_odmowy="vat.tylko_czynny",
    ),
    PrzykladOperacji(
        klucz="vat.korekta_pojazdu_policz",
        opis=(
            "Zmiana samochodu na firmowe w czerwcu 2027 r. u czynnej firmy: pojazd 60 000 zł, podatek 1200 zł, "
            "udział z 50 % na 100 %, korekta 570 zł."
        ),
        przygotuj=_firma_czynna,
        teksty=(
            ("zmiana", "NA_FIRMOWE"),
            ("podatek", "1200"),
            ("wartosc_poczatkowa", "60000"),
            ("miesiac_nabycia", "2027-03-01"),
            ("miesiac_zmiany", "2027-06-01"),
            ("udzial_przed", "0.5"),
            ("proporcja", "1"),
        ),
        wynik=OBLICZENIE_KOREKTY,
    ),
)
