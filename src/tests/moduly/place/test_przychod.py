"""Przychód z samochodu, zwolnienie z art. 21 i koszty: przykłady A, U i K z N06-place-1-8, wartości przepisane z opisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane import Plec
from eliczydlo.moduly.place.dane_przychod import DaneKosztow, DaneSamochodu, DaneZwolnienia, RodzajSamochodu
from eliczydlo.moduly.place.dane_umowa import Kup, RodzajUmowy
from eliczydlo.moduly.place.dane_kadry import PunktArt21
from eliczydlo.moduly.place.podstawy import ROZ_SKLADEK_5_2
from eliczydlo.moduly.place.reguly_przychod import WYBOR_KOSZTOW, WYBOR_SAMOCHODU, WYBOR_ZWOLNIENIA_ART21
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Tabela, Wartosc, WierszTabeli

_OKNO = Okno(date(2025, 1, 1), None)
_PODSTAWA = Podstawa("DU/1991/350", "art. 12 ust. 2a")

# Wartości z przepisy/dane (krok 1-1) dla 2026 r.: samochód, wiek, limit zwolnień, koszty i stawki.
_WARTOSCI: dict[str, tuple[Decimal, Jednostka]] = {
    "place.samochod_dni_miesiaca": (Decimal(30), Jednostka.DNI),
    "rdzen.wiek_ulgi_mlodych": (Decimal(26), Jednostka.LATA),
    "rdzen.wiek_ulgi_seniora_kobiety": (Decimal(60), Jednostka.LATA),
    "rdzen.wiek_ulgi_seniora_mezczyzny": (Decimal(65), Jednostka.LATA),
    "rdzen.ulga_powrot_lata": (Decimal(4), Jednostka.LATA),
    "rdzen.limit_przychodow_zwolnionych": (Decimal(85528), Jednostka.ZL),
    "place.kup_miesieczne": (Decimal(250), Jednostka.ZL),
    "place.kup_dojazd_miesieczne": (Decimal(300), Jednostka.ZL),
    "place.kup_roczne": (Decimal(3000), Jednostka.ZL),
    "place.kup_dojazd_roczne": (Decimal(3600), Jednostka.ZL),
    "place.kup_wiele_roczne": (Decimal(4500), Jednostka.ZL),
    "place.kup_wiele_dojazd_roczne": (Decimal(5400), Jednostka.ZL),
    "place.kup_zlecenie_stawka": (Decimal("0.20"), Jednostka.ULAMEK),
    "place.kup_autorskie_stawka": (Decimal("0.50"), Jednostka.ULAMEK),
}


def _tabela(klucz: str) -> Tabela:
    if klucz == "place.samochod_ryczalt":
        wiersze = (
            WierszTabeli(
                "do_60_kw_albo_elektryczny", "do 60 kW albo elektryczny", None, None, False,
                (Wartosc("kwota", "Kwota", Decimal(250), Jednostka.ZL, _OKNO, (_PODSTAWA,)),),
            ),
            WierszTabeli(
                "pozostale", "pozostałe", None, None, False,
                (Wartosc("kwota", "Kwota", Decimal(400), Jednostka.ZL, _OKNO, (_PODSTAWA,)),),
            ),
        )
        return Tabela(klucz, "Ryczałt za prywatny użytek samochodu", None, wiersze, _OKNO, (_PODSTAWA,))
    if klucz == "pit.skala":
        wiersze = (
            WierszTabeli("1", "do 120 000 zł", None, Decimal(120000), False, ()),
            WierszTabeli("2", "ponad 120 000 zł", Decimal(120000), None, False, ()),
        )
        return Tabela(klucz, "Skala podatkowa", Jednostka.ZL, wiersze, _OKNO, (_PODSTAWA,))
    raise KeyError(f"nieznana tabela {klucz}")


class PrzepisyPrzychod:
    """Protokół `Przepisy` tylko dla przychodu, zwolnień i kosztów. Klucze spoza tych reguł nie są potrzebne."""

    stan_prawny = date(2027, 1, 2)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc, jednostka = _WARTOSCI[klucz]
        return Wartosc(klucz, "Wartość testowa", wartosc, jednostka, _OKNO, (_PODSTAWA,))

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez reguły przychodu.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        return _tabela(klucz)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> object:
        raise NotImplementedError("Terminy nie są używane przez reguły przychodu.")

    def obowiazuje(self, klucz: str, dzien: date) -> object:
        raise NotImplementedError("Stosowanie nie jest używane przez reguły przychodu.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> object:
        raise NotImplementedError("Brzmienie nie jest używane przez reguły przychodu.")


PRZEPISY = PrzepisyPrzychod()
CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


# Samochód: przykłady A-01 do A-08. Wartość to przychód po odpłatności.
@pytest.mark.parametrize(
    ("nr", "rodzaj", "dni", "odplatnosc", "przychod"),
    [
        pytest.param("A-01", RodzajSamochodu.DO_60_KW_ALBO_ELEKTRYCZNY, None, "0", "250", id="A-01"),
        pytest.param("A-02", RodzajSamochodu.POZOSTALE, 7, "0", "93.33", id="A-02"),
        pytest.param("A-03", RodzajSamochodu.POZOSTALE, None, "100", "300", id="A-03"),
        pytest.param("A-04", RodzajSamochodu.DO_60_KW_ALBO_ELEKTRYCZNY, 5, "50", "0", id="A-04"),
        pytest.param("A-05", RodzajSamochodu.DO_60_KW_ALBO_ELEKTRYCZNY, 11, "0", "91.67", id="A-05"),
        pytest.param("A-07", RodzajSamochodu.DO_60_KW_ALBO_ELEKTRYCZNY, 30, "0", "250", id="A-07"),
        pytest.param("A-08", RodzajSamochodu.DO_60_KW_ALBO_ELEKTRYCZNY, 29, "0", "241.67", id="A-08"),
    ],
)
def test_samochod_przyklady(
    nr: str, rodzaj: RodzajSamochodu, dni: int | None, odplatnosc: str, przychod: str,
) -> None:
    dane = DaneSamochodu(rodzaj=rodzaj, dni=dni, odplatnosc=Decimal(odplatnosc))
    ob = policz(WYBOR_SAMOCHODU, dane, cechy=CECHY, na_dzien=date(2026, 3, 31), przepisy=PRZEPISY)
    assert ob.kwota("przychod").wartosc == Decimal(przychod), nr


def test_samochod_31_dni_odmowa() -> None:
    # A-06: 31 dni nie mieści się w miesiącu, więc program odmawia polem `dni`.
    dane = DaneSamochodu(rodzaj=RodzajSamochodu.DO_60_KW_ALBO_ELEKTRYCZNY, dni=31, odplatnosc=Decimal(0))
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_SAMOCHODU, dane, cechy=CECHY, na_dzien=date(2026, 3, 31), przepisy=PRZEPISY)
    assert blad.value.kod == "place.samochod_dni"
    assert blad.value.pole == "dni"


@dataclass(frozen=True, slots=True)
class _Zwolnienie:
    nr: str
    dzien: date
    wynagrodzenie: str
    zwolnione: str
    zwolniony_zasilek: str = "0"
    zasilek: str = "0"
    urodzona: date = date(1985, 1, 1)
    plec: Plec = Plec.MEZCZYZNA
    rezygnacja: bool = False
    oswiadczenie: PunktArt21 | None = None
    rok_od: int | None = None
    rok_do: int | None = None
    wykorzystano: str = "0"


# Zwolnienie z art. 21 ust. 1: przykłady U-01 do U-20 (bez U-16, który odmawia osobno).
_ZWOLNIENIA: tuple[_Zwolnienie, ...] = (
    _Zwolnienie("U-01", date(2026, 5, 19), "5000", "5000", urodzona=date(2000, 5, 20)),
    _Zwolnienie("U-02", date(2026, 5, 20), "5000", "5000", urodzona=date(2000, 5, 20)),
    _Zwolnienie("U-03", date(2026, 5, 21), "5000", "0", urodzona=date(2000, 5, 20)),
    _Zwolnienie("U-04", date(2026, 5, 19), "5000", "0", urodzona=date(2000, 5, 20), rezygnacja=True),
    _Zwolnienie(
        "U-05", date(2026, 6, 30), "5528", "5528",
        oswiadczenie=PunktArt21.RODZINA_153, wykorzystano="80000",
    ),
    _Zwolnienie(
        "U-06", date(2026, 6, 30), "5529", "5528",
        oswiadczenie=PunktArt21.RODZINA_153, wykorzystano="80000",
    ),
    _Zwolnienie(
        "U-07", date(2026, 6, 30), "5527", "5527",
        oswiadczenie=PunktArt21.RODZINA_153, wykorzystano="80000",
    ),
    _Zwolnienie(
        "U-08", date(2026, 6, 30), "400", "400", zasilek="300", zwolniony_zasilek="128",
        oswiadczenie=PunktArt21.RODZINA_153, wykorzystano="85000",
    ),
    _Zwolnienie(
        "U-09", date(2026, 12, 31), "5000", "5000",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2023, rok_do=2026,
    ),
    _Zwolnienie(
        "U-10", date(2027, 1, 1), "5000", "0",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2023, rok_do=2026,
    ),
    _Zwolnienie(
        "U-11", date(2026, 1, 1), "5000", "5000",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2026, rok_do=2029,
    ),
    _Zwolnienie(
        "U-12", date(2026, 12, 31), "5000", "0",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2027, rok_do=2030,
    ),
    _Zwolnienie(
        "U-13", date(2026, 5, 20), "5000", "0", urodzona=date(1966, 5, 20), plec=Plec.KOBIETA,
        oswiadczenie=PunktArt21.SENIOR_154,
    ),
    _Zwolnienie(
        "U-14a", date(2026, 5, 21), "5000", "5000", urodzona=date(1966, 5, 20), plec=Plec.KOBIETA,
        oswiadczenie=PunktArt21.SENIOR_154,
    ),
    _Zwolnienie(
        "U-14b", date(2026, 5, 19), "5000", "0", urodzona=date(1966, 5, 20), plec=Plec.KOBIETA,
        oswiadczenie=PunktArt21.SENIOR_154,
    ),
    _Zwolnienie(
        "U-15", date(2026, 5, 21), "5000", "5000", urodzona=date(1961, 5, 20),
        oswiadczenie=PunktArt21.SENIOR_154,
    ),
    _Zwolnienie(
        "U-17", date(2026, 1, 2), "5000", "5000",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2026, rok_do=2029,
    ),
    _Zwolnienie(
        "U-18", date(2027, 1, 2), "5000", "0",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2023, rok_do=2026,
    ),
    _Zwolnienie(
        "U-19a", date(2027, 12, 30), "5000", "5000",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2026, rok_do=2027,
    ),
    _Zwolnienie(
        "U-19b", date(2027, 12, 31), "5000", "5000",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2026, rok_do=2027,
    ),
    _Zwolnienie(
        "U-19c", date(2028, 1, 1), "5000", "0",
        oswiadczenie=PunktArt21.POWROT_152, rok_od=2026, rok_do=2027,
    ),
    _Zwolnienie("U-20", date(2026, 6, 30), "5075", "5075", urodzona=date(2001, 6, 1)),
)


@pytest.mark.parametrize("caso", [pytest.param(c, id=c.nr) for c in _ZWOLNIENIA])
def test_zwolnienie_przyklady(caso: _Zwolnienie) -> None:
    dane = DaneZwolnienia(
        wynagrodzenie=Decimal(caso.wynagrodzenie),
        zasilek_macierzynski=Decimal(caso.zasilek),
        data_urodzenia=caso.urodzona,
        plec=caso.plec,
        rezygnacja_148=caso.rezygnacja,
        oswiadczenie=caso.oswiadczenie,
        rok_od=caso.rok_od,
        rok_do=caso.rok_do,
        wykorzystano=Decimal(caso.wykorzystano),
    )
    ob = policz(WYBOR_ZWOLNIENIA_ART21, dane, cechy=CECHY, na_dzien=caso.dzien, przepisy=PRZEPISY)
    assert ob.kwota("zwolnione_wynagrodzenie").wartosc == Decimal(caso.zwolnione), caso.nr
    assert ob.kwota("zwolniony_zasilek").wartosc == Decimal(caso.zwolniony_zasilek), caso.nr


def test_zwolnienie_powrot_bez_roku_odmowa() -> None:
    # U-16: ulga powrotna bez roku początku albo końca to odmowa polem `rok_od`.
    dane = DaneZwolnienia(
        wynagrodzenie=Decimal(5000),
        zasilek_macierzynski=Decimal(0),
        data_urodzenia=date(1985, 1, 1),
        plec=Plec.MEZCZYZNA,
        rezygnacja_148=False,
        oswiadczenie=PunktArt21.POWROT_152,
        rok_od=None,
        rok_do=2029,
        wykorzystano=Decimal(0),
    )
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_ZWOLNIENIA_ART21, dane, cechy=CECHY, na_dzien=date(2026, 6, 30), przepisy=PRZEPISY)
    assert blad.value.kod == "place.powrot_bez_roku"
    assert blad.value.pole == "rok_od"


@dataclass(frozen=True, slots=True)
class _Koszt:
    nr: str
    rodzaj: RodzajUmowy
    kup: Kup
    przychod: str
    wynik: str
    zwolniony: str = "0"
    przychod_autorski: str = "0"
    skladki: str = "0"
    podwyzszone: bool = False
    wiele: bool = False
    w_miesiacu: str = "0"
    w_roku: str = "0"
    autorskie_w_roku: str = "0"
    zwolnione_etat_w_roku: str = "0"
    kup_autorski: str | None = None
    skladki_op: str | None = None
    skladki_zw: str | None = None
    przychod_op: str | None = None


# Koszty uzyskania przychodów: przykłady K-01 do K-20 z N06-place-1-8.
_KOSZTY: tuple[_Koszt, ...] = (
    _Koszt(
        "K-01", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "5000", "250",
        skladki="685.50", skladki_op="685.50", skladki_zw="0", przychod_op="5000",
    ),
    _Koszt("K-02", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "5000", "250", w_roku="2750"),
    _Koszt("K-03", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "5000", "249", w_roku="2751"),
    _Koszt("K-04", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "5000", "250", w_roku="2749"),
    _Koszt("K-05", RodzajUmowy.UMOWA_O_PRACE, Kup.PODWYZSZONE, "5000", "300", podwyzszone=True, w_miesiacu="0"),
    _Koszt(
        "K-06", RodzajUmowy.UMOWA_O_PRACE, Kup.PODWYZSZONE, "5000", "200",
        podwyzszone=True, wiele=True, w_roku="5200",
    ),
    _Koszt("K-07", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "5000", "200", wiele=True, w_roku="4300"),
    _Koszt(
        "K-08", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "5000", "100",
        zwolniony="4900", skladki="685.50", skladki_op="13.71", skladki_zw="671.79", przychod_op="100",
    ),
    _Koszt("K-09", RodzajUmowy.UMOWA_ZLECENIA, Kup.PROCENT20, "1000", "177.48", skladki="112.60"),
    _Koszt(
        "K-10", RodzajUmowy.UMOWA_O_DZIELO, Kup.TWORCA, "10000", "5000",
        przychod_autorski="10000", kup_autorski="5000",
    ),
    _Koszt(
        "K-11", RodzajUmowy.UMOWA_O_DZIELO, Kup.TWORCA, "10000", "5000",
        przychod_autorski="10000", autorskie_w_roku="115000", kup_autorski="5000",
    ),
    _Koszt(
        "K-12", RodzajUmowy.UMOWA_O_DZIELO, Kup.TWORCA, "10000", "4999",
        przychod_autorski="10000", autorskie_w_roku="115001", kup_autorski="4999",
    ),
    _Koszt(
        "K-13", RodzajUmowy.UMOWA_O_DZIELO, Kup.TWORCA, "10000", "5000",
        przychod_autorski="10000", autorskie_w_roku="114999", kup_autorski="5000",
    ),
    _Koszt(
        "K-14", RodzajUmowy.UMOWA_O_PRACE, Kup.TWORCA, "8000", "1250",
        przychod_autorski="3000", zwolnione_etat_w_roku="85528", autorskie_w_roku="33472", kup_autorski="1000",
    ),
    _Koszt("K-15", RodzajUmowy.POWOLANIE, Kup.PODSTAWOWE, "1000", "250"),
    _Koszt("K-16", RodzajUmowy.UMOWA_ZLECENIA, Kup.BRAK, "1000", "0"),
    _Koszt("K-17", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "5000", "0", w_miesiacu="250"),
    _Koszt(
        "K-18", RodzajUmowy.UMOWA_O_PRACE, Kup.TWORCA, "8000", "1544.35",
        przychod_autorski="3000", skladki="1096.80", skladki_op="1096.80", kup_autorski="1294.35",
    ),
    _Koszt(
        "K-19", RodzajUmowy.UMOWA_O_PRACE, Kup.TWORCA, "8000", "1594.35",
        przychod_autorski="3000", skladki="1096.80", skladki_op="1096.80", kup_autorski="1294.35",
        podwyzszone=True,
    ),
    _Koszt("K-20", RodzajUmowy.UMOWA_O_PRACE, Kup.PODSTAWOWE, "0", "0"),
)


@pytest.mark.parametrize("caso", [pytest.param(c, id=c.nr) for c in _KOSZTY])
def test_koszty_przyklady(caso: _Koszt) -> None:
    dane = DaneKosztow(
        rodzaj=caso.rodzaj,
        kup=caso.kup,
        podwyzszone=caso.podwyzszone,
        przychod=Decimal(caso.przychod),
        przychod_zwolniony=Decimal(caso.zwolniony),
        przychod_autorski=Decimal(caso.przychod_autorski),
        skladki_ubezpieczonego=Decimal(caso.skladki),
        wiele_stosunkow=caso.wiele,
        kup_w_miesiacu=Decimal(caso.w_miesiacu),
        kup_w_roku=Decimal(caso.w_roku),
        kup_autorskie_w_roku=Decimal(caso.autorskie_w_roku),
        zwolnione_etat_w_roku=Decimal(caso.zwolnione_etat_w_roku),
    )
    ob = policz(WYBOR_KOSZTOW, dane, cechy=CECHY, na_dzien=date(2026, 6, 30), przepisy=PRZEPISY)
    assert ob.kwota("kup").wartosc == Decimal(caso.wynik), caso.nr
    if caso.kup_autorski is not None:
        assert ob.kwota("kup_autorski").wartosc == Decimal(caso.kup_autorski), caso.nr
    if caso.skladki_op is not None:
        assert ob.kwota("skladki_opodatkowane").wartosc == Decimal(caso.skladki_op), caso.nr
    if caso.skladki_zw is not None:
        assert ob.kwota("skladki_zwolnione").wartosc == Decimal(caso.skladki_zw), caso.nr
    if caso.przychod_op is not None:
        assert ob.kwota("przychod_opodatkowany").wartosc == Decimal(caso.przychod_op), caso.nr


def test_koszty_procent_na_etacie_blad_pary() -> None:
    # Koszt procentowy dotyczy zlecenia i dzieła. Para z etatem nie ma podstawy, więc reguła nie liczy jej po cichu.
    dane = DaneKosztow(
        rodzaj=RodzajUmowy.UMOWA_O_PRACE,
        kup=Kup.PROCENT20,
        podwyzszone=False,
        przychod=Decimal(1000),
        przychod_zwolniony=Decimal(0),
        przychod_autorski=Decimal(0),
        skladki_ubezpieczonego=Decimal(0),
        wiele_stosunkow=False,
        kup_w_miesiacu=Decimal(0),
        kup_w_roku=Decimal(0),
        kup_autorskie_w_roku=Decimal(0),
        zwolnione_etat_w_roku=Decimal(0),
    )
    with pytest.raises(ValueError):
        policz(WYBOR_KOSZTOW, dane, cechy=CECHY, na_dzien=date(2026, 6, 30), przepisy=PRZEPISY)


def test_zaokraglenie_widoczne_przed_groszem() -> None:
    # Wartość dokładna przed zaokrągleniem zostaje w śladzie, a krok zaokrąglenia jest osobną kwotą z groszem.
    dane = DaneSamochodu(rodzaj=RodzajSamochodu.POZOSTALE, dni=7, odplatnosc=Decimal(0))
    ob = policz(WYBOR_SAMOCHODU, dane, cechy=CECHY, na_dzien=date(2026, 3, 31), przepisy=PRZEPISY)
    assert ob.kwota("cena_za_dni_surowa").wartosc == Decimal(2800) / Decimal(30)
    assert ob.kwota("cena_za_dni").wartosc == Decimal("93.33")
    assert ob.kwota("cena_za_dni").zaokraglenie is Zaokraglenie.GROSZ_OD_POLOWY


def test_zaokraglenie_procentu_widoczne_przed_groszem() -> None:
    dane = DaneKosztow(
        rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
        kup=Kup.PROCENT20,
        podwyzszone=False,
        przychod=Decimal(1000),
        przychod_zwolniony=Decimal(0),
        przychod_autorski=Decimal(0),
        skladki_ubezpieczonego=Decimal("112.60"),
        wiele_stosunkow=False,
        kup_w_miesiacu=Decimal(0),
        kup_w_roku=Decimal(0),
        kup_autorskie_w_roku=Decimal(0),
        zwolnione_etat_w_roku=Decimal(0),
    )
    ob = policz(WYBOR_KOSZTOW, dane, cechy=CECHY, na_dzien=date(2026, 6, 30), przepisy=PRZEPISY)
    assert ob.kwota("kup_procentowy_surowy").wartosc == Decimal("177.480")
    assert ob.kwota("kup_procentowy").wartosc == Decimal("177.48")
    assert ob.kwota("kup_procentowy").zaokraglenie is Zaokraglenie.GROSZ_OD_POLOWY
    assert ob.kwota("kup_procentowy").przepisy == ()
    assert ob.kwota("skladki_opodatkowane").przepisy == (ROZ_SKLADEK_5_2,)
