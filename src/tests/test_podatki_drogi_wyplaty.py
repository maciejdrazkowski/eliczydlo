"""Rachunek dróg wypłaty zysku ze spółki z o.o. i porównanie ze spółką (`podatki/drogi_wyplaty.py`).

Kwoty oczekiwane liczone ręcznie w docstringach. Stawki z rejestru reguł:
CIT 9 % i 19 %, dywidenda 19 %, skala 12 % i 32 % do 120 000 zł, kwota zmniejszająca 3 600 zł,
koszt podstawowy 250 zł miesięcznie (3 000 zł rocznie), składka zdrowotna 9 %, przeciętne
wynagrodzenie z IV kwartału 2025 r. 9 228,64 zł (ryczałt 100 % przy przychodzie 60 000–300 000 zł),
FP 1 % i FS 1,45 %, danina 4 % od 1 000 000 zł, najem 8,5 % do 100 000 zł, 12,5 % powyżej
(15 % od 1.01.2027 dla podmiotu powiązanego), ZUS prognoza 9 420 zł w 2026 r. (60 % = 5 652 zł).

Wyniki to szacunek z danych wpisanych ręcznie, nie porada podatkowa, prawna ani inwestycyjna.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.podatki import drogi_wyplaty as dw


def _na_drodze(rows: tuple[dw.DrogaWyplaty, ...], kod: str) -> dw.DrogaWyplaty:
    return next(droga for droga in rows if droga.kod == kod)


def test_dywidenda_powolanie_najem_i_faktura_dla_100_000_w_2026():
    """Kwota 100 000 zł, CIT 9 %, 2026, inne dochody 0, ryczałt 8,5 %, składka ustalona przez innych klientów.

    Dywidenda: 100 000 × 0,91 × 0,81 = 73 710.
    Powołanie: składka 9 % = 9 000; PIT (100 000 − 3 000) × 12 % − 3 600 = 8 040; na rękę 100 000 − 9 000 − 8 040 = 82 960.
    Mieszanka: pensja B = min(100 000; 120 000 + 3 000) = 100 000, więc cała kwota to pensja = 82 960.
    Najem: 100 000 × 8,5 % = 8 500, na rękę 91 500.
    Faktura z JDG, składka ustalona: 100 000 × 8,5 % = 8 500, składek 0, na rękę 91 500.
    """
    rows = dw.drogi_wyplaty(
        kwota=Decimal("100000"),
        stawka_cit=Decimal("0.09"),
        rok=2026,
        inne_dochody_skala=Decimal("0"),
        stawka_ryczaltu_jdg=Decimal("0.085"),
        skladka_jdg_ustalona=True,
    )
    na_reke = {droga.kod: droga.na_reke for droga in rows}
    assert na_reke == {
        "dywidenda": 73710,
        "powolanie": 82960,
        "mieszanka": 82960,
        "najem": 91500,
        "faktura_jdg": 91500,
    }


def test_powolanie_mieszanka_i_najem_w_2026_oraz_najem_powiazany_w_2027():
    """Kwota 200 000 zł, CIT 9 %, inne dochody 0, 2026.

    Dywidenda: 200 000 × 0,91 × 0,81 = 147 420.
    Powołanie: składka 18 000; PIT (200 000 − 3 000) = 197 000: 120 000 × 12 % + 77 000 × 32 % − 3 600
    = 14 400 + 24 640 − 3 600 = 35 440; na rękę 200 000 − 18 000 − 35 440 = 146 560.
    Mieszanka: B = min(200 000; 123 000) = 123 000; składka 11 070; PIT (123 000 − 3 000) × 12 % − 3 600 = 10 800;
    pensja netto 123 000 − 11 070 − 10 800 = 101 130; reszta 77 000 × 0,91 × 0,81 = 56 756,70;
    razem 157 886,70, czyli 157 887.
    Najem 2026, podmiot powiązany: 100 000 × 8,5 % + 100 000 × 12,5 % = 21 000, na rękę 179 000.
    Najem 2027, podmiot powiązany: 100 000 × 8,5 % + 100 000 × 15 % = 23 500, na rękę 176 500.
    """
    rows_2026 = dw.drogi_wyplaty(kwota=Decimal("200000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("0"))
    na_reke_2026 = {droga.kod: droga.na_reke for droga in rows_2026}
    assert _na_drodze(rows_2026, "dywidenda").na_reke == 147420
    assert na_reke_2026["powolanie"] == 146560
    assert na_reke_2026["mieszanka"] == 157887
    assert na_reke_2026["najem"] == 179000

    rows_2027 = dw.drogi_wyplaty(kwota=Decimal("200000"), stawka_cit=Decimal("0.09"), rok=2027, inne_dochody_skala=Decimal("0"))
    assert _na_drodze(rows_2027, "najem").na_reke == 176500


def test_cit_9_i_19_procent_dla_dywidendy_i_powolania_50_000_w_2026():
    """Kwota 50 000 zł, inne dochody 0, 2026.

    Dywidenda przy CIT 9 %: 50 000 × 0,91 × 0,81 = 36 855.
    Dywidenda przy CIT 19 %: 50 000 × 0,81 × 0,81 = 32 805.
    Powołanie w obu wariantach: składka 4 500; PIT (50 000 − 3 000) × 12 % − 3 600 = 2 040;
    na rękę 50 000 − 4 500 − 2 040 = 43 460. Powołanie nie zależy od CIT spółki.
    """
    przy_9 = dw.drogi_wyplaty(kwota=Decimal("50000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("0"))
    przy_19 = dw.drogi_wyplaty(kwota=Decimal("50000"), stawka_cit=Decimal("0.19"), rok=2026, inne_dochody_skala=Decimal("0"))
    assert _na_drodze(przy_9, "dywidenda").na_reke == 36855
    assert _na_drodze(przy_19, "dywidenda").na_reke == 32805
    assert _na_drodze(przy_9, "powolanie").na_reke == 43460
    assert _na_drodze(przy_19, "powolanie").na_reke == 43460


def test_inne_dochody_zmieniaja_powolanie_i_mieszanke_w_2026():
    """CIT 9 %, 2026.

    Kwota 63 000 zł, inne dochody 60 000 zł. Powołanie: składka 5 670; PIT od 63 000 − 3 000 + 60 000 = 120 000
    wynosi 10 800, PIT od samych 60 000 zł wynosi 3 600; różnica 7 200; na rękę 63 000 − 5 670 − 7 200 = 50 130.
    Dywidenda: 63 000 × 0,91 × 0,81 = 46 437,30, czyli 46 437.

    Kwota 100 000 zł, inne dochody 120 000 zł. Powołanie: składka 9 000; PIT od 100 000 − 3 000 + 120 000 = 217 000
    wynosi 14 400 + 97 000 × 32 % − 3 600 = 41 840, PIT od 120 000 zł wynosi 10 800; różnica 31 040;
    na rękę 100 000 − 9 000 − 31 040 = 59 960. Dywidenda: 73 710.
    Mieszanka: B = min(100 000; max(0; 120 000 − 120 000 + 3 000)) = 3 000; pensja netto 3 000 − 270 − 0 = 2 730;
    reszta 97 000 × 0,91 × 0,81 = 71 498,70; razem 74 228,70, czyli 74 229.
    """
    pierwsza = dw.drogi_wyplaty(
        kwota=Decimal("63000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("60000")
    )
    assert _na_drodze(pierwsza, "powolanie").na_reke == 50130
    assert _na_drodze(pierwsza, "dywidenda").na_reke == 46437

    druga = dw.drogi_wyplaty(
        kwota=Decimal("100000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("120000")
    )
    assert _na_drodze(druga, "powolanie").na_reke == 59960
    assert _na_drodze(druga, "dywidenda").na_reke == 73710
    assert _na_drodze(druga, "mieszanka").na_reke == 74229


def test_brak_odpowiedzi_o_innych_dochodach_zostawia_puste_wiersze_na_koncu():
    """Kwota 100 000 zł, CIT 9 %, 2026, bez odpowiedzi o innych dochodach (None), bez stawki ryczałtu.

    Dywidenda: 73 710. Najem: 100 000 × 8,5 % = 8 500, na rękę 91 500. Powołanie i mieszanka nie mogą
    policzyć PIT bez innych dochodów, więc kwoty są puste z powodem „Podaj inne dochody na skali.
    Gdy ich nie masz, wpisz 0.”. Faktura z JDG bez stawki ryczałtu jest pusta z powodem „Podaj stawkę ryczałtu.”.
    Puste wiersze stoją na końcu, a wiersze z kwotą są posortowane malejąco po na rękę.
    """
    rows = dw.drogi_wyplaty(kwota=Decimal("100000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=None)
    assert [droga.kod for droga in rows[:2]] == ["najem", "dywidenda"]
    assert rows[0].na_reke == 91500
    assert rows[1].na_reke == 73710
    puste = rows[2:]
    assert [droga.kod for droga in puste] == ["powolanie", "mieszanka", "faktura_jdg"]
    assert all(droga.na_reke is None for droga in puste)
    assert _na_drodze(rows, "powolanie").powod == "Podaj inne dochody na skali. Gdy ich nie masz, wpisz 0."
    assert _na_drodze(rows, "mieszanka").powod == "Podaj inne dochody na skali. Gdy ich nie masz, wpisz 0."
    assert _na_drodze(rows, "faktura_jdg").powod == "Podaj stawkę ryczałtu."


def test_danina_solidarnosciowa_wchodzi_do_pola_pit_dla_powolania_w_2026():
    """Kwota 1 500 000 zł, CIT 9 %, 2026, inne dochody 0.

    Powołanie: składka 9 % = 135 000. PIT od 1 500 000 − 3 000 = 1 497 000: 14 400 + 1 377 000 × 32 % − 3 600
    = 451 440. Danina: (1 497 000 − 1 000 000) × 4 % = 19 880. Pole pit to 451 440 + 19 880 = 471 320.
    Na rękę 1 500 000 − 135 000 − 471 320 = 893 680.
    Dywidenda: 1 500 000 × 0,91 × 0,81 = 1 105 650, bez daniny.
    Mieszanka: pensja 123 000 daje netto 101 130 (bez daniny, bo 120 000 < 1 000 000); reszta
    1 377 000 × 0,91 × 0,81 = 1 014 986,70 bez daniny; razem 1 116 116,70, czyli 1 116 117.
    """
    rows = dw.drogi_wyplaty(kwota=Decimal("1500000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("0"))
    powolanie = _na_drodze(rows, "powolanie")
    assert powolanie.skladka_zdrowotna == 135000
    assert powolanie.pit == 471320
    assert powolanie.na_reke == 893680
    assert _na_drodze(rows, "dywidenda").na_reke == 1105650
    assert _na_drodze(rows, "mieszanka").na_reke == 1116117


def test_faktura_z_jdg_bez_skladek_i_z_pelnym_zus_w_2026():
    """Kwota 100 000 zł, 2026, inne dochody 0, ryczałt 8,5 %, spółka jedyny klient JDG.

    Zdrowotna za miesiąc przy przychodzie 60 000–300 000 zł: 9 228,64 × 9 % = 830,58, rocznie 9 966,96.
    Bez składek społecznych: podstawa 100 000 − 9 966,96 / 2 = 95 016,52; podatek 95 016,52 × 8,5 % = 8 076,40;
    na rękę 100 000 − 8 076,40 − 9 966,96 = 81 956,64, czyli 81 957.
    Z pełnym ZUS 2026 (społeczne 21 459,48, w tym Fundusz Pracy 1 661,64): podstawa
    100 000 − 4 983,48 − (21 459,48 − 1 661,64) = 75 218,68; podatek 6 393,59; na rękę
    100 000 − 6 393,59 − 21 459,48 − 9 966,96 = 62 179,97, czyli 62 180.
    Oba wiersze są poniżej powołania 82 960, a drugi także poniżej dywidendy 73 710.
    """
    zus = dw.pelny_zus_roczny(2026)
    assert zus.spoleczne == Decimal("21459.48")
    assert zus.fundusz_pracy == Decimal("1661.64")

    bez_skladek = dw.drogi_wyplaty(
        kwota=Decimal("100000"),
        stawka_cit=Decimal("0.09"),
        rok=2026,
        inne_dochody_skala=Decimal("0"),
        stawka_ryczaltu_jdg=Decimal("0.085"),
        skladka_jdg_ustalona=False,
    )
    assert _na_drodze(bez_skladek, "faktura_jdg").na_reke == 81957

    z_zus = dw.drogi_wyplaty(
        kwota=Decimal("100000"),
        stawka_cit=Decimal("0.09"),
        rok=2026,
        inne_dochody_skala=Decimal("0"),
        stawka_ryczaltu_jdg=Decimal("0.085"),
        skladka_jdg_ustalona=False,
        spoleczne_jdg=Decimal("21459.48"),
        fundusz_pracy_jdg=Decimal("1661.64"),
    )
    faktura = _na_drodze(z_zus, "faktura_jdg")
    assert faktura.na_reke == 62180
    assert faktura.skladka_zdrowotna == Decimal("9966.96")
    assert faktura.spoleczne == Decimal("21459.48")


def test_faktura_bez_rejestru_zdrowotnej_na_2027_ma_pusty_wiersz_z_powodem(przecietne_iv_kw):
    """Kwota 100 000 zł, 2027, inne dochody 0, ryczałt 8,5 %, spółka jedyny klient JDG.

    Fixtura `przecietne_iv_kw` zdejmuje z rejestru przeciętne wynagrodzenie IV kwartału na 2027 r. (obwieszczenie GUS
    jeszcze nie ogłoszone), więc składki zdrowotnej JDG nie da się policzyć: faktura ma puste kwoty z powodem
    „Program nie zna jeszcze składki zdrowotnej na 2027.”.
    Dywidenda: 73 710. Powołanie: 82 960, bo składka 9 % i PIT na skali nie wymagają tego rejestru.
    """
    przecietne_iv_kw(2027, None)
    rows = dw.drogi_wyplaty(
        kwota=Decimal("100000"),
        stawka_cit=Decimal("0.09"),
        rok=2027,
        inne_dochody_skala=Decimal("0"),
        stawka_ryczaltu_jdg=Decimal("0.085"),
        skladka_jdg_ustalona=False,
    )
    faktura = _na_drodze(rows, "faktura_jdg")
    assert faktura.na_reke is None
    assert faktura.powod == "Program nie zna jeszcze składki zdrowotnej na 2027."
    assert _na_drodze(rows, "dywidenda").na_reke == 73710
    assert _na_drodze(rows, "powolanie").na_reke == 82960


def test_faktura_bez_odpowiedzi_o_skladkach_ma_pusty_wiersz_z_powodem():
    """Kwota 100 000 zł, 2026, ryczałt 8,5 %, brak odpowiedzi, czy JDG płaci składki z innych klientów.

    Faktura z JDG ma puste kwoty z powodem „Odpowiedz, czy płacisz już składki z innych klientów.”.
    Pozostałe drogi liczą się dalej: dywidenda 73 710.
    """
    rows = dw.drogi_wyplaty(
        kwota=Decimal("100000"),
        stawka_cit=Decimal("0.09"),
        rok=2026,
        inne_dochody_skala=Decimal("0"),
        stawka_ryczaltu_jdg=Decimal("0.085"),
        skladka_jdg_ustalona=None,
    )
    faktura = _na_drodze(rows, "faktura_jdg")
    assert faktura.na_reke is None
    assert faktura.powod == "Odpowiedz, czy płacisz już składki z innych klientów."
    assert _na_drodze(rows, "dywidenda").na_reke == 73710


def test_estonski_cit_odmawia_a_brak_zysku_odmawia_dla_zera_i_ujemnej_kwoty():
    """Estoński CIT: odmowa z kodem sytuacje.estonski_cit i dosłownym zdaniem ze zlecenia.

    Kwota 0 i kwota −1 zł przy zwykłym CIT: „Nie ma zysku do wypłaty.” z kodem sytuacje.brak_zysku.
    """
    with pytest.raises(PodatkiError) as estonski:
        dw.drogi_wyplaty(
            kwota=Decimal("100000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("0"), estonski_cit=True
        )
    assert estonski.value.kod == "sytuacje.estonski_cit"
    assert str(estonski.value) == "Ten rachunek dotyczy zwykłego CIT. Drogi na estońskim opisuje karta D09."

    for kwota in (Decimal("0"), Decimal("-1")):
        with pytest.raises(NieprawidloweDaneError) as brak:
            dw.drogi_wyplaty(kwota=kwota, stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("0"))
        assert brak.value.kod == "sytuacje.brak_zysku"
        assert str(brak.value) == "Nie ma zysku do wypłaty."


def test_pelny_zus_roczny_2026_z_funduszem_pracy():
    """2026: podstawa pełnego ZUS 60 % × 9 420 zł = 5 652 zł.

    Miesięcznie: emerytalna 19,52 % = 1 103,27; rentowa 8 % = 452,16; wypadkowa 1,67 % = 94,39
    (50 % z 3,33 %); FP + FS 2,45 % = 138,47. Razem 1 788,29 × 12 = 21 459,48.
    Fundusz Pracy (FP + FS) rocznie 138,47 × 12 = 1 661,64.
    """
    zus = dw.pelny_zus_roczny(2026)
    assert zus == dw.PelnyZus(spoleczne=Decimal("21459.48"), fundusz_pracy=Decimal("1661.64"))


def test_porownanie_spolki_dwoch_wspolnikow_i_jedynego_w_2026():
    """Zysk 100 000 zł, księgowość spółki 14 400 zł, CIT 9 %, 2026, zdrowotna wspólnika 9 966,96 zł.

    Y = 100 000 − 14 400 = 85 600.
    Dwóch wspólników: pensja każdego min(42 800; 123 000) = 42 800; składka 3 852; PIT (42 800 − 3 000) × 12 % − 3 600
    = 1 176; netto 42 800 − 3 852 − 1 176 = 37 772; razem 2 × 37 772 = 75 544. Reszty 0.
    Jedyny wspólnik: B = min(85 600; 123 000 + 19 797,84) = 85 600; składka 9 % = 7 704; podstawa skali 85 600 − 3 000
    − 19 797,84 = 62 802,16, zaokrąglona do 62 802 zł (art. 63 § 1 Ordynacji); PIT 62 802 × 12 % − 3 600 = 3 936,24;
    wynik 85 600 − 7 704 − 3 936,24 − 21 459,48 − 9 966,96 = 42 533,32, czyli 42 533.
    """
    rows = dw.porownanie_spolki(
        zysk=Decimal("100000"),
        ksiegowosc_spolki=Decimal("14400"),
        stawka_cit=Decimal("0.09"),
        spoleczne=Decimal("21459.48"),
        fundusz_pracy=Decimal("1661.64"),
        zdrowotna_wspolnika=Decimal("9966.96"),
        rok=2026,
    )
    assert _na_drodze(rows, "dwoch_wspolnikow").na_reke == 75544
    assert _na_drodze(rows, "jedyny_wspolnik").na_reke == 42533
    assert _na_drodze(rows, "dwoch_wspolnikow").zalozenie == (
        "Kwota dla dwóch osób razem; obie pełnią funkcję i nie mają innych dochodów na skali"
    )
    assert _na_drodze(rows, "jedyny_wspolnik").zalozenie == (
        "Pensja do progu skali, reszta dywidendą; bez innych dochodów na skali"
    )


def test_porownanie_spolki_w_2027_bez_skladki_zdrowotnej_wspolnika():
    """Ten sam zysk i księgowość co wyżej, rok 2027, składka zdrowotna wspólnika nieznana (None).

    Dwóch wspólników liczy się dalej: 75 544 (ta sama skala i ta sama składka 9 % od pensji).
    Jedyny wspólnik nie ma kwoty, bo składka zdrowotna wspólnika jest nieznana; powód „Program nie zna jeszcze składki
    zdrowotnej na 2027.”.
    """
    rows = dw.porownanie_spolki(
        zysk=Decimal("100000"),
        ksiegowosc_spolki=Decimal("14400"),
        stawka_cit=Decimal("0.09"),
        spoleczne=Decimal("21459.48"),
        fundusz_pracy=Decimal("1661.64"),
        zdrowotna_wspolnika=None,
        rok=2027,
    )
    assert _na_drodze(rows, "dwoch_wspolnikow").na_reke == 75544
    jedyny = _na_drodze(rows, "jedyny_wspolnik")
    assert jedyny.na_reke is None
    assert jedyny.powod == "Program nie zna jeszcze składki zdrowotnej na 2027."


def test_porownanie_spolki_bez_zysku_po_ksiegowosci_odmawia():
    """Zysk 14 400 zł, księgowość 14 400 zł: Y = 0, więc odmowa „Nie ma zysku do wypłaty.”."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        dw.porownanie_spolki(
            zysk=Decimal("14400"),
            ksiegowosc_spolki=Decimal("14400"),
            stawka_cit=Decimal("0.09"),
            spoleczne=Decimal("0"),
            fundusz_pracy=Decimal("0"),
            zdrowotna_wspolnika=Decimal("0"),
            rok=2026,
        )
    assert blad.value.kod == "sytuacje.brak_zysku"


def test_porownanie_spolki_powyzej_progu_pensji_w_2026():
    """Zysk 314 400 zł, księgowość spółki 14 400 zł, CIT 9 %, 2026, dane jak w teście dwóch wspólników wyżej.

    Y = 314 400 − 14 400 = 300 000.
    Dwóch wspólników: pensja min(150 000; 123 000) = 123 000. Składka 9 % = 11 070. PIT (123 000 − 3 000) × 12 % − 3 600 = 10 800.
    Netto z pensji 123 000 − 11 070 − 10 800 = 101 130, dla dwóch osób 202 260. Reszta 300 000 − 246 000 = 54 000:
    CIT 9 % = 4 860, dywidenda 49 140 − 19 % (9 336,60) = 39 803,40. Razem 242 063,40, czyli 242 063.
    Jedyny wspólnik: próg B = 123 000 + 19 797,84 = 142 797,84 < Y, więc B = 142 797,84. Składka 9 % = 12 851,8056.
    Podstawa skali 142 797,84 − 3 000 − 19 797,84 = 120 000, PIT 120 000 × 12 % − 3 600 = 10 800.
    Netto z pensji 142 797,84 − 12 851,8056 − 10 800 = 119 146,0344. Reszta 157 202,16: CIT 14 148,1944, po CIT 143 053,9656,
    dywidenda 19 % = 27 180,2535, netto 115 873,7121. Suma 235 019,7465 − 21 459,48 − 9 966,96 = 203 593,3065, czyli 203 593.
    """
    rows = dw.porownanie_spolki(
        zysk=Decimal("314400"),
        ksiegowosc_spolki=Decimal("14400"),
        stawka_cit=Decimal("0.09"),
        spoleczne=Decimal("21459.48"),
        fundusz_pracy=Decimal("1661.64"),
        zdrowotna_wspolnika=Decimal("9966.96"),
        rok=2026,
    )
    assert _na_drodze(rows, "dwoch_wspolnikow").na_reke == 242063
    assert _na_drodze(rows, "jedyny_wspolnik").na_reke == 203593


def test_mieszanka_pensja_ograniczona_do_progu_przy_innych_dochodach_w_2026():
    """Kwota 100 000 zł, CIT 9 %, 2026, inne dochody na skali 121 000 zł.

    Pensja w mieszance to min(100 000; 120 000 − 121 000 + 3 000) = 2 000 zł. Koszt 3 000 zł jest ograniczony do pensji,
    więc podstawa z pensji wynosi 0 i PIT nie rośnie (PIT od 121 000 zł minus PIT od 121 000 zł = 0).
    Składka 9 % od 2 000 = 180; netto z pensji 1 820.
    Reszta 98 000: CIT 9 % = 8 820, po CIT 89 180, dywidenda 19 % = 16 944,20, netto 72 235,80.
    Razem 74 055,80, czyli 74 056.
    """
    rows = dw.drogi_wyplaty(
        kwota=Decimal("100000"), stawka_cit=Decimal("0.09"), rok=2026, inne_dochody_skala=Decimal("121000")
    )
    assert _na_drodze(rows, "mieszanka").na_reke == 74056


def test_stawka_cit_spoza_rejestru_odmawia_calosci_z_procentem():
    """Stawka CIT 15 % nie ma reguły na 2026 (CIT to 9 % albo 19 %): odmowa całości z kodem podatki.stawka_cit_spoza_rejestru.

    Komunikat pokazuje stawkę w procentach, „Stawka CIT 15% …”, a nie ułamek 0.15.
    """
    with pytest.raises(PodatkiError) as drogi:
        dw.drogi_wyplaty(kwota=Decimal("100000"), stawka_cit=Decimal("0.15"), rok=2026, inne_dochody_skala=Decimal("0"))
    assert drogi.value.kod == "podatki.stawka_cit_spoza_rejestru"
    assert "Stawka CIT 15% " in str(drogi.value)
    assert "0.15" not in str(drogi.value)

    with pytest.raises(PodatkiError) as porownanie:
        dw.porownanie_spolki(
            zysk=Decimal("100000"),
            ksiegowosc_spolki=Decimal("14400"),
            stawka_cit=Decimal("0.15"),
            spoleczne=Decimal("21459.48"),
            fundusz_pracy=Decimal("1661.64"),
            zdrowotna_wspolnika=Decimal("9966.96"),
            rok=2026,
        )
    assert porownanie.value.kod == "podatki.stawka_cit_spoza_rejestru"


def test_najem_2027_bez_podmiotu_powiazanego_stawka_12_5_procent():
    """Najem 200 000 zł w 2027 r., podmiot niepowiązany: 8,5 % do progu 100 000 zł, 12,5 % od nadwyżki.

    PIT: 100 000 × 8,5 % = 8 500 i 100 000 × 12,5 % = 12 500, razem 21 000; na rękę 179 000.
    Dla podmiotu powiązanego w tym roku byłoby 176 500 (15 % od nadwyżki). Różnica 2 500 zł = 100 000 × (15 % − 12,5 %).
    """
    rows = dw.drogi_wyplaty(
        kwota=Decimal("200000"),
        stawka_cit=Decimal("0.09"),
        rok=2027,
        inne_dochody_skala=Decimal("0"),
        podmiot_powiazany=False,
    )
    assert _na_drodze(rows, "najem").na_reke == 179000
